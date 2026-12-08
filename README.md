# Live AI Monitor · 抖音直播 AI 旁听分析工具

> **浏览器正常看直播，本地 AI 旁听出复盘报告** —— 专为唱歌 / 才艺 / 聊天 / PK 主播及直播运营打造的轻量级本地复盘工具。

## 它是干什么的？

抖音官方不向个人开放“拉取任意直播间音频流和弹幕”的 API，而使用第三方抓包或模拟协议存在风控与封号风险。

本工具采用**最安全、零风控的“旁听”方案**：
1. **无侵入监听**：你用电脑浏览器正常打开任意直播间，脚本仅通过 Windows **WASAPI Loopback** 捕获电脑扬声器正在播放的系统声音（不抓包、不登录、不碰平台接口）。
2. **本地语音转写**：内置 [`faster-whisper`](https://github.com/SYSTRAN/faster-whisper) 在本地 CPU 离线将直播声音转成**带精确时间戳的中文逐字稿**（自动适配国内镜像源，无需额外安装 FFmpeg）。
3. **硬指标自动统计**：
   - 录制总时长、识别句数、总字数、平均语速（字/分钟）
   - **冷场 / 切歌空档检测**：自动标出所有 **≥ 5 秒**的无语音时间段（方便唱歌主播排查前奏过长、低头找歌冷场等问题）
   - **高频话术触发统计**：自动统计「点歌/互动钩子」「关注/灯牌留人」「PK/拉票/守塔」「感谢/情绪反馈」四类话术的触发次数与时间戳
4. **AI 深度复盘报告**：支持接入任意 OpenAI 兼容大模型（DeepSeek、通义千问、OpenAI、硅基流动、火山豆包、本地 Ollama 等），自动输出结构化复盘（掉人风险点、节奏诊断、话术改写、下场行动项）；**不填 API Key 也能离线使用**。

---

## 输出产物

每次旁听结束后，会在 `sessions\<YYYYMMDD_HHMMSS>\` 目录下生成：

| 文件 | 说明 |
|---|---|
| `report.md` | 完整 Markdown 复盘报告（硬指标 + 冷场明细 + 话术统计 + AI 深度分析 + 逐字稿） |
| `transcript.txt` | 纯带时间戳逐字稿（如 `[00:12 - 00:18] 欢迎新进来的朋友...`） |
| `audio.wav` | 本次监听录制的原始音频，支持后续用 `--wav` 重新分析 |

---

## 环境要求与安装（Windows）

- **操作系统**：Windows 10 / 11（依赖 Windows WASAPI Loopback 系统音频回采）
- **Python**：3.10 – 3.12（推荐使用 [`uv`](https://docs.astral.sh/uv/) 一键管理独立虚拟环境）

```powershell
# 1. 克隆仓库
git clone https://github.com/JennyLJY/live-ai-monitor.git
cd live-ai-monitor

# 2. 创建独立 Python 3.12 环境并安装依赖（国内镜像加速）
uv venv --python 3.12 .venv
uv pip install --system-certs -i https://pypi.tuna.tsinghua.edu.cn/simple --python .venv\Scripts\python.exe -r requirements.txt
```

---

## 快速开始

1. 用电脑浏览器正常打开要分析的抖音直播间（确保电脑扬声器有声音、未静音）。
2. 运行启动脚本：

```powershell
# 手动控制模式：想结束时按 Ctrl+C，立刻自动转写并生成报告
.\start.ps1

# 定时旁听模式：录制 5 分钟后自动停止并出报告
.\start.ps1 -Minutes 5

# 极速模式（CPU 更快，精度略低于默认 small）
.\start.ps1 -Minutes 5 -Model tiny

# 自定义直播间定位（让 AI 按对应赛道复盘）
.\start.ps1 -Minutes 10 -Role "唱歌才艺直播间（场均5-10人冷启动期）"

# 重新分析已有音频文件（跳过录制）
.\start.ps1 -Wav "sessions\20261206_192300\audio.wav"
```

---

## 如何接入大模型（核心配置）

本工具使用标准 **OpenAI Chat Completions 兼容接口**（纯 Python 标准库 `urllib` 调用，无需安装额外 SDK）。

### 第一步：创建 `.env` 配置文件

在项目根目录把 `.env.example` 复制一份并重命名为 `.env`（`.env` 已写入 `.gitignore`，不会被提交到 GitHub）。

### 第二步：按你要接入的模型填写配置

#### 1. DeepSeek（推荐，性价比最高、中文复盘效果极佳）
```env
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_API_KEY=sk-你的DeepSeekKey
LLM_MODEL=deepseek-chat
```

#### 2. 通义千问（阿里云百炼 DashScope 兼容接口）
```env
LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
LLM_API_KEY=sk-你的百炼APIKey
LLM_MODEL=qwen-plus
```

#### 3. 硅基流动（SiliconFlow，支持 Qwen / DeepSeek 等多模型）
```env
LLM_BASE_URL=https://api.siliconflow.cn/v1
LLM_API_KEY=sk-你的硅基流动Key
LLM_MODEL=deepseek-ai/DeepSeek-V3
```

#### 4. OpenAI 官方
```env
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=sk-你的OpenAIKey
LLM_MODEL=gpt-4o-mini
```

#### 5. 本地纯离线模型（Ollama，100% 隐私、零 API 费用）
先在本地启动 Ollama 并拉取模型（例如 `ollama pull qwen2.5:7b`），然后配置：
```env
LLM_BASE_URL=http://localhost:11434/v1
LLM_API_KEY=ollama
LLM_MODEL=qwen2.5:7b
```
> 注：Ollama 不校验密钥，但 `LLM_API_KEY` 需填任意非空字符串（如 `ollama`）以触发自动调用。

#### 6. 零配置离线模式（不填 `LLM_API_KEY`）
如果你暂时不打算接任何 API，直接留空 `LLM_API_KEY` 即可运行。脚本仍然会自动完成：
- 本地 `faster-whisper` 语音转写
- 冷场 / 切歌空档检测与高频话术统计
- 在 `report.md` 末尾附带**一键可复制的复盘 Prompt**，你可以直接把逐字稿贴给任何聊天 AI（Copilot / DeepSeek / 豆包 / Kimi）生成报告。

---

## Whisper 语音模型选择

| 参数 `-Model` | 体积 | CPU 速度 | 适用场景 |
|---|---|---|---|
| `tiny` | ~75 MB | 最快 | 快速测试或低配笔记本 |
| `base` | ~145 MB | 快 | 日常轻量复盘 |
| `small`（默认） | ~465 MB | 中等 | **推荐**：中文口语与歌词识别准确度均衡 |
| `medium` | ~1.5 GB | 较慢 | 对转写精度要求极高的长场次复盘 |

> 首次运行会自动通过 `https://hf-mirror.com` 下载对应模型到本地缓存，后续运行完全离线。如需使用官方源，可在环境变量中设置 `HF_ENDPOINT=https://huggingface.co`。

---

## 常见问题

- **录完提示“捕获音频块: 0”或未识别到语音？**  
  请确认浏览器直播间没有静音，且声音是从 Windows 默认扬声器播放的（而非单独路由到未选中的蓝牙/虚拟声卡）。
- **为什么唱歌直播间里会有较多 ≥ 5 秒“空白”？**  
  纯音乐前奏/间奏没有清晰人声时会被记为空档；你可以借此检查每首歌的前奏是否过长、切歌停顿是否超过 5 秒。

## 免责声明

本工具仅用于个人复盘自身直播表现或学习公开直播内容的话术节奏。请尊重主播版权与平台规则，勿将录制的音频或转写内容用于商业分发或侵权用途。

