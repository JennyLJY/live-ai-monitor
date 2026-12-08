import argparse
import datetime
import json
import os
import re
import sys
import time
import urllib.request
import urllib.error
import wave
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Default to HF mirror if user didn't specify one (faster & more reliable in CN)
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import numpy as np
import pyaudiowpatch as pyaudio
from faster_whisper import WhisperModel

BASE_DIR = Path(__file__).resolve().parent
SESSIONS_DIR = BASE_DIR / "sessions"

KEYWORD_GROUPS = {
    "点歌/互动钩子": ["点歌", "公屏", "扣1", "扣一", "打在公屏", "想听", "插队", "下一首"],
    "关注/灯牌留人": ["关注", "灯牌", "粉丝团", "点点关注", "新进来的", "别划走", "留下来"],
    "PK/拉票/守塔": ["pk", "PK", "守塔", "偷塔", "上票", "加成", "惩罚", "大哥", "榜一", "最后十秒", "最后10秒", "倒计时"],
    "感谢/情绪反馈": ["谢谢", "感谢", "欢迎", "辛苦", "么么哒", "厉害", "太棒了"],
}


def load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def fmt_ts(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    m, sec = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{sec:02d}" if h else f"{m:02d}:{sec:02d}"


def record_system_audio(output_wav: Path, duration_minutes: float | None = None) -> float:
    """Capture Windows WASAPI loopback audio (browser playback) to WAV."""
    p = pyaudio.PyAudio()
    try:
        dev = p.get_default_wasapi_loopback()
        channels = int(dev["maxInputChannels"])
        rate = int(dev["defaultSampleRate"])
        chunk = 1024

        print(f"[1/3] 正在监听系统声音: {dev['name']} ({rate}Hz, {channels}ch)")
        if duration_minutes:
            print(f"      计划录制 {duration_minutes} 分钟（也可随时按 Ctrl+C 提前结束并生成报告）")
        else:
            print("      浏览器打开直播间即可；想结束时按 Ctrl+C，脚本会自动转写并出报告...")

        frames: list[bytes] = []
        start_time = time.time()
        max_seconds = duration_minutes * 60.0 if duration_minutes else None

        def callback(in_data, frame_count, time_info, status):
            frames.append(in_data)
            return (None, pyaudio.paContinue)

        stream = p.open(
            format=pyaudio.paInt16,
            channels=channels,
            rate=rate,
            frames_per_buffer=chunk,
            input=True,
            input_device_index=int(dev["index"]),
            stream_callback=callback,
        )
        stream.start_stream()

        last_printed = -1
        try:
            while True:
                time.sleep(0.2)
                elapsed = time.time() - start_time
                sec_int = int(elapsed)
                if sec_int != last_printed and sec_int % 5 == 0:
                    last_printed = sec_int
                    print(f"      已录制 {fmt_ts(elapsed)} ...", flush=True)
                if max_seconds is not None and elapsed >= max_seconds:
                    break
        except KeyboardInterrupt:
            print("\n      已手动停止录制。", flush=True)
        finally:
            elapsed = time.time() - start_time
            print(f"      录制完成，总时长: {fmt_ts(elapsed)}（捕获音频块: {len(frames)}）", flush=True)
            stream.stop_stream()
            stream.close()

        # If speaker was completely silent during test, write 1s of silence so WAV is valid
        audio_bytes = b"".join(frames) if frames else (b"\x00\x00" * channels * rate)
        with wave.open(str(output_wav), "wb") as wf:
            wf.setnchannels(channels)
            wf.setsampwidth(p.get_sample_size(pyaudio.paInt16))
            wf.setframerate(rate)
            wf.writeframes(audio_bytes)

        return elapsed
    finally:
        p.terminate()


def get_wav_duration(wav_path: Path) -> float:
    try:
        with wave.open(str(wav_path), "rb") as wf:
            return wf.getnframes() / float(wf.getframerate())
    except Exception:
        return 0.0


def load_wav_16k_mono(wav_path: Path) -> np.ndarray:
    """Load PCM16 WAV with stdlib wave + numpy and resample to 16kHz mono float32."""
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sample_rate = wf.getframerate()
        sampwidth = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth * 8}-bit (expected 16-bit PCM)")
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if sample_rate != 16000 and len(audio) > 0:
        new_len = int(round(len(audio) * 16000.0 / sample_rate))
        old_idx = np.linspace(0.0, len(audio) - 1, num=len(audio), dtype=np.float32)
        new_idx = np.linspace(0.0, len(audio) - 1, num=new_len, dtype=np.float32)
        audio = np.interp(new_idx, old_idx, audio).astype(np.float32)
    return audio


def transcribe_audio(wav_path: Path, model_size: str, language: str) -> list[dict]:
    print(f"[2/3] 加载语音识别模型 (faster-whisper: {model_size}) 并转写中...", flush=True)
    audio_np = load_wav_16k_mono(wav_path)
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    segments_iter, info = model.transcribe(
        audio_np,
        language=language,
        vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=500),
    )
    segments = []
    for seg in segments_iter:
        text = seg.text.strip()
        if text:
            segments.append({
                "start": float(seg.start),
                "end": float(seg.end),
                "text": text,
            })
    print(f"      转写完成，共识别 {len(segments)} 句语音（检测语言: {info.language}, 置信度: {info.language_probability:.2f}）")
    return segments


def compute_metrics(segments: list[dict], total_duration: float, silence_threshold: float = 5.0) -> dict:
    full_text = "".join(s["text"] for s in segments)
    char_count = len(re.sub(r"\s+", "", full_text))
    duration_min = max(total_duration / 60.0, 1e-6)
    chars_per_min = round(char_count / duration_min, 1)

    # Silence / dead-air gaps (including start and between segments)
    gaps = []
    prev_end = 0.0
    for s in segments:
        gap = s["start"] - prev_end
        if gap >= silence_threshold:
            gaps.append({
                "start": prev_end,
                "end": s["start"],
                "duration": round(gap, 1),
            })
        prev_end = max(prev_end, s["end"])
    if total_duration - prev_end >= silence_threshold:
        gaps.append({
            "start": prev_end,
            "end": total_duration,
            "duration": round(total_duration - prev_end, 1),
        })

    # Keyword hits
    keyword_hits = {}
    for group, words in KEYWORD_GROUPS.items():
        hits = []
        for s in segments:
            low = s["text"].lower()
            matched = [w for w in words if w.lower() in low]
            if matched:
                hits.append({
                    "time": fmt_ts(s["start"]),
                    "words": matched,
                    "text": s["text"],
                })
        keyword_hits[group] = hits

    return {
        "total_duration": total_duration,
        "segment_count": len(segments),
        "char_count": char_count,
        "chars_per_min": chars_per_min,
        "gaps": gaps,
        "keyword_hits": keyword_hits,
    }


def call_llm_analysis(transcript_text: str, metrics: dict, role_hint: str) -> str | None:
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    base_url = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
    model = os.environ.get("LLM_MODEL", "deepseek-chat").strip()

    if not api_key:
        return None

    system_prompt = (
        "你是一位资深抖音直播运营与复盘教练，擅长唱歌/才艺/聊天/PK直播间诊断。"
        "请基于语音逐字稿和客观节奏指标，给出犀利、具体、可直接落地的中文复盘报告。"
    )
    gaps_summary = (
        "\n".join(f"- {fmt_ts(g['start'])} ~ {fmt_ts(g['end'])}（空白 {g['duration']} 秒）" for g in metrics["gaps"][:15])
        or "无明显超过5秒的纯空白停顿"
    )
    user_prompt = f"""请帮我复盘这段直播监听记录（直播类型/目标：{role_hint}）：

【客观节奏数据】
- 监听总时长：{fmt_ts(metrics['total_duration'])}
- 识别语音句数：{metrics['segment_count']} 句，总字数：{metrics['char_count']} 字，平均语速：{metrics['chars_per_min']} 字/分钟
- 超过 5 秒的停顿/无语音空档（可能是纯伴奏/切歌冷场）：
{gaps_summary}

【带时间戳逐字稿】
{transcript_text[:12000]}

请严格按以下 5 个模块输出复盘：
1. 整体节奏与定位判断（唱歌/聊天/拉票比例是否失衡）
2. 3 个最容易导致观众划走的掉人风险点（请引用具体时间戳和原话）
3. 本场做得好的 2 个亮点
4. 话术直接改写（挑 3 句原话，改成更容易留人/引导关注或点歌的高转化版本）
5. 下一场立刻能改的 3 条行动项
"""

    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.4,
    }).encode("utf-8")

    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    print(f"[3/3] 正在调用大模型 ({model}) 生成深度复盘报告...")
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"].strip()
    except Exception as exc:
        print(f"      [警告] 大模型调用失败（不影响本地报告生成）: {exc}")
        return None


def build_report(
    session_dir: Path,
    segments: list[dict],
    metrics: dict,
    ai_report: str | None,
    role_hint: str,
) -> Path:
    transcript_lines = [f"[{fmt_ts(s['start'])} - {fmt_ts(s['end'])}] {s['text']}" for s in segments]
    transcript_text = "\n".join(transcript_lines) if transcript_lines else "（未识别到清晰人声，请检查系统音量或直播间是否静音）"

    (session_dir / "transcript.txt").write_text(transcript_text, encoding="utf-8")

    lines = [
        f"# 直播旁听 AI 分析报告（{session_dir.name}）",
        "",
        f"- **分析场景**：{role_hint}",
        f"- **监听时长**：{fmt_ts(metrics['total_duration'])}",
        f"- **识别句数 / 总字数**：{metrics['segment_count']} 句 / {metrics['char_count']} 字（平均 {metrics['chars_per_min']} 字/分钟）",
        f"- **≥ 5 秒空白/冷场次数**：{len(metrics['gaps'])} 次",
        "",
        "---",
        "",
        "## 一、冷场 / 切歌空档检测（≥ 5 秒无语音）",
        "> 注：若该时段正在播纯音乐前奏/伴奏也会显示在此，可用来排查切歌冷场与前奏过长问题。",
        "",
    ]
    if metrics["gaps"]:
        for g in metrics["gaps"]:
            lines.append(f"- `{fmt_ts(g['start'])} ~ {fmt_ts(g['end'])}`（持续 **{g['duration']} 秒**）")
    else:
        lines.append("- 本次监听未发现 ≥ 5 秒的连续无语音空档。")

    lines += ["", "## 二、高频话术触发统计", ""]
    for group, hits in metrics["keyword_hits"].items():
        lines.append(f"### {group}（共 {len(hits)} 次）")
        if hits:
            for h in hits[:10]:
                lines.append(f"- `[{h['time']}]`（命中：{', '.join(h['words'])}）{h['text']}")
        else:
            lines.append("- 未检测到相关话术")
        lines.append("")

    lines += ["---", "", "## 三、AI 深度复盘报告", ""]
    if ai_report:
        lines.append(ai_report)
    else:
        lines += [
            "> 当前未配置 `LLM_API_KEY`，已为你生成本地硬指标报告。你可以在 `.env` 中填入 DeepSeek / 通义千问 / OpenAI Key 实现自动深度复盘，或者直接把下方整段逐字稿复制给任意 AI（如 Copilot / DeepSeek / 豆包）：",
            "",
            "```text",
            f"请作为资深抖音直播运营教练，帮我复盘以下【{role_hint}】直播旁听逐字稿：",
            "1) 指出 3 个最容易导致观众划走的掉人风险点（引用时间戳）；",
            "2) 评估唱歌/聊天/拉票节奏是否失衡；",
            "3) 挑 3 句原话直接改写成高留人/高互动话术；",
            "4) 给出下一场立刻可执行的 3 条改进建议。",
            "```",
        ]

    lines += ["", "---", "", "## 四、完整带时间戳逐字稿", "", "```text", transcript_text, "```", ""]

    report_path = session_dir / "report.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path


def main() -> None:
    load_dotenv(BASE_DIR / ".env")

    parser = argparse.ArgumentParser(description="浏览器看直播 + 本地 AI 旁听分析脚本")
    parser.add_argument("--minutes", type=float, default=None, help="定时录制分钟数（不填则一直录到按 Ctrl+C）")
    parser.add_argument("--wav", type=str, default=None, help="直接分析已有 WAV 音频文件（跳过录制）")
    parser.add_argument("--model", type=str, default="small", choices=["tiny", "base", "small", "medium"], help="Whisper 识别模型大小（默认 small）")
    parser.add_argument("--lang", type=str, default="zh", help="识别语言（默认 zh）")
    parser.add_argument("--role", type=str, default="唱歌才艺/聊天/PK直播间", help="直播间类型提示（用于 AI 复盘）")
    parser.add_argument("--silence", type=float, default=5.0, help="冷场检测阈值秒数（默认 5 秒）")
    args = parser.parse_args()

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    session_dir = SESSIONS_DIR / ts
    session_dir.mkdir(parents=True, exist_ok=True)

    if args.wav:
        wav_path = Path(args.wav).resolve()
        if not wav_path.exists():
            print(f"错误：找不到音频文件 {wav_path}")
            sys.exit(1)
        total_duration = get_wav_duration(wav_path)
        print(f"[1/3] 使用已有音频: {wav_path}（时长 {fmt_ts(total_duration)}）")
    else:
        wav_path = session_dir / "audio.wav"
        total_duration = record_system_audio(wav_path, args.minutes)

    segments = transcribe_audio(wav_path, args.model, args.lang)
    metrics = compute_metrics(segments, total_duration, silence_threshold=args.silence)

    transcript_text = "\n".join(f"[{fmt_ts(s['start'])} - {fmt_ts(s['end'])}] {s['text']}" for s in segments)
    ai_report = call_llm_analysis(transcript_text, metrics, args.role) if segments else None
    report_path = build_report(session_dir, segments, metrics, ai_report, args.role)

    print("\n================ 完成 ================")
    print(f"分析报告: {report_path}")
    print(f"逐字稿:   {session_dir / 'transcript.txt'}")
    if not args.wav:
        print(f"原始录音: {wav_path}")


if __name__ == "__main__":
    main()
