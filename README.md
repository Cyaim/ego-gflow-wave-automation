# ego-gflow-wave-automation

> **By [Cyaim](https://github.com/Cyaim)** · GitHub：[Cyaim/ego-gflow-wave-automation](https://github.com/Cyaim/ego-gflow-wave-automation)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](./requirements.txt)
[![gflow MCP / CLI](https://img.shields.io/badge/Google%20Flow-gflow%20MCP%20%2F%20CLI-4285F4.svg)](#双引擎分工架构)
[![ego(lite) Browser](https://img.shields.io/badge/Browser-ego(lite)%20TaskSpace-111827.svg)](https://lite.ego.app/)
[![Audio Beat-Sync](https://img.shields.io/badge/Audio-BPM%20%2F%20Drop%20%2F%20Beat--Cut-ff6b35.svg)](#5-独立专业音频与配乐卡点成片完全离线-0-费用--可选-byok-suno)
[![Release v1.1.0](https://img.shields.io/badge/Release-v1.1.0-16a34a.svg)](https://github.com/Cyaim/ego-gflow-wave-automation/releases/latest)

一套可直接交给 AI Agent（**Antigravity / Claude Code / Codex / Cursor / Gemini CLI**）调用的 **「`ego(lite)` 浏览器执行层 + `gflow`（Google Flow：Nano Banana 生图 / Omni & Veo 视频）+ 独立专业音画卡点引擎」全链路自动化生产 Skill 与工具包**。

零第三方聚合站绑定、零返佣中转费，完整打通 **前置防错切片 → 双引擎并发波次 → RFC 9457 防重扣对账 → Contact Sheet 自动质检 → BPM/Drop 自动卡点混剪与 `-14 LUFS` 闪避混音** 闭环。

---

## 全链路架构图

```mermaid
flowchart LR
    M["1. 任务清单 & 前置静态体检<br/>wave_splitter.py<br/>拦截退役模型/互斥参数/缺图"] --> E{"2. 双引擎波次调度"}
    E -- "引擎 1: gflow MCP/CLI" --> G["Nano Banana 2.1/Pro/Lite (0积分生图)<br/>Omni 1.2 / Veo Lite (max_credits上限)<br/>RFC 9457 charged 状态机防重扣"]
    E -- "引擎 2: ego(lite) 浏览器" --> B["独立后台 TaskSpace + <=5 Tab 并行<br/>@N 语义快照 / handOff 人工接管<br/>page.fetch 补下 missing_media_ids 图片"]
    G --> P["3. 统一后处理与质检<br/>wave_postprocess.py + qc_contact_sheet.py<br/>免费 1080p/2k 超分 + 接触表长图"]
    B --> P
    P --> A["4. 离线音画卡点成片<br/>audio_beat_analyzer.py + audio_workbench.py<br/>BPM/Drop 识别 → 自动卡点混剪 → 闪避混音 -14 LUFS"]
```

---

## 双引擎分工架构

| 维度 | 引擎 1：`gflow`（MCP / CLI 主力引擎） | 引擎 2：`ego(lite)`（浏览器执行层） |
| :--- | :--- | :--- |
| **底层机制** | 优先调用已注册的 33 个 `gflow_*` MCP 工具，或通过 `gflow_wave_runner.py` 调度 CLI | 通过 `ego-browser`（兼容 v2.2.1 & v2.3+）的 `TaskSpace` + 多 `Page` 并行 + `@N` 语义快照驱动网页 |
| **核心优势** | 预检余额、`max_credits` 预算硬上限、RFC 9457 账单状态（`charged: no/maybe/yes`）、免费 `1080p`/`2k` 导出、`movie run` 断点续跑 | 继承日常 Chrome 登录态、后台独立 `TaskSpace` 不抢前台鼠标、遇验证码 `handOff()` 人工接管、`page.fetch({ saveAs })` 带 Cookie 直下 |
| **最佳场景** | 批量 Nano Banana 生图（0 Flow 视频积分）、Omni 1.2 / Veo Lite 视频生产、批量超分与拼装 | 补下 `gflow download` 不支持的 `missing_media_ids` 图片、可视化巡检项目、扩展至任意网页端创作台 |

---

## 当前活跃模型速查（避免调用已退役模型）

> 批量生成前建议运行 `python scripts/check_env.py --check-models`（或 MCP `gflow_list_models`）确认实时 `retires_on` 字段，优先选用 `retires_on: null` 的模型：

- **生图模型（消耗每日图像配额，0 Flow 视频积分）**：
  - `nano2` / `nano2.1`（Nano Banana 2.1，默认主力，最多 10 张参考图）
  - `nano-pro`（Nano Banana Pro，高质量商业精修，最多 10 张参考图）
  - `nano2-lite`（Nano Banana 2 Lite，极速低延迟，最多 3 张参考图）
  - 画幅：`1:1`、`9:16`、`16:9`、`4:3`、`3:4`，单次 `count` 为 `1–4`
- **视频模型（消耗 Flow 视频积分，务必配 `--max-credits`）**：
  - `omni-1.2-flash` / `omni-1.2`（主力推荐，3–15 秒，最多 7 张参考图/角色，支持 `360p`/`720p` 与 `video edit`）
  - `veo-lite`（Veo 3.1 Lite，4/6/8 秒，最多 3 张参考图，性价比高）
  - `veo-lite-lp`（低优先级排队版 Veo 3.1 Lite）
  - ⚠️ **避免调用已退役模型**：`omni-flash`、`veo-fast`、`veo-quality`（`wave_splitter.py` 默认前置拦截）
  - 画幅：仅支持 `9:16` 或 `16:9`（无方形视频）

---

## 快速安装

### 方式 1：Git 克隆到对应 Agent 的 Skills 目录（推荐）

```bash
# Antigravity / Codex / 通用 .agents/skills
git clone https://github.com/Cyaim/ego-gflow-wave-automation.git ~/.agents/skills/ego-gflow-wave-automation

# Claude Code
git clone https://github.com/Cyaim/ego-gflow-wave-automation.git ~/.claude/skills/ego-gflow-wave-automation

# Cursor
git clone https://github.com/Cyaim/ego-gflow-wave-automation.git ~/.cursor/skills/ego-gflow-wave-automation
```

*(Windows PowerShell 可将 `~` 替换为 `$HOME`，例如 `$HOME\.agents\skills\ego-gflow-wave-automation`。)*

### 方式 2：免 Git 下载 Release ZIP 包

前往 [Releases](https://github.com/Cyaim/ego-gflow-wave-automation/releases/latest) 下载最新版 `ego-gflow-wave-automation-v1.1.0.zip`，解压后将里面的 `ego-gflow-wave-automation` 文件夹放到上述任意 `skills/` 目录即可自动加载。

### 安装依赖与环境自检（零扣费）

```powershell
pip install -r requirements.txt
python scripts/check_env.py --check-models
```

- **`gflow`**：需提前完成一次官方登录（`gflow auth login --browser chrome`），之后随时可用 `gflow auth status --json`（或 MCP `gflow_auth_status`）做零扣费探活。
- **`ego(lite)`**：从 [https://lite.ego.app/](https://lite.ego.app/) 安装并完成首次引导，安装后执行 `ego-browser skill` 验证。
- **`ffmpeg` / `ffprobe`**：视频质检与音画卡点依赖系统 `PATH` 中的 `ffmpeg` 和 `ffprobe`（Windows：`winget install Gyan.FFmpeg`；macOS：`brew install ffmpeg`）。

---

## 安装后直接这样对 Agent 说

- *「用 `ego-gflow-wave-automation` 按 3 条/波用 `nano2` 批量生成这 9 张 16:9 电影分镜首帧，跑完自动拼一张 Contact Sheet 质检图」*
- *「把刚才挑出的 4 张首帧用 `omni-1.2-flash` 跑 `i2v` 6 秒视频，每条 `max_credits` 上限 50，完事帮我 0 积分导成 1080p 并质检」*
- *「用 `ego(lite)` 在后台独立 TaskSpace 补下刚才 `missing_media_ids` 里缺失的图片并归档」*
- *「用 `audio_beat_analyzer` 分析 `./bgm.mp3` 的 BPM 和 Drop，再把 `./final` 里的视频按节拍自动卡点混剪成 1080p 成片，并叠上 `./narration.mp3` 做人声闪避混音」*

---

## 核心命令行用法

### 1. 批量任务切片与前置静态校验（零扣费）

```powershell
python scripts/wave_splitter.py examples/wave_image_manifest.example.json --wave-size 3 --out-dir ./workspace/waves
```

### 2. 引擎 1：`gflow` 波次执行（支持 `--dry-run` 与防重扣断点续跑）

```powershell
# 演练检查命令与预算上限（0 消耗）
python scripts/gflow_wave_runner.py ./workspace/waves/wave_01_manifest.json --out-dir ./workspace/outputs --max-credits 100 --dry-run

# 实际运行（带防风控抖动与断点续跑，遇到 charged=maybe/yes 绝不自动重发）
python scripts/gflow_wave_runner.py ./workspace/waves/wave_01_manifest.json --out-dir ./workspace/outputs --max-credits 100 --jitter 2-5 --resume
```

*(在已挂载 `gflow` MCP 的 Agent 对话中，Agent 会按 `SKILL.md` 优先直接调用 `gflow_*` MCP 工具。)*

### 3. 引擎 2：`ego(lite)` 浏览器多 Tab 波次桥接（Windows 安全 `.mjs`）

```powershell
# 页面探活（遇登录/验证码自动 task.handOff() 交由人工）
python scripts/ego_wave_bridge.py emit-probe --space "gflow-wave-01" --url "https://labs.google/fx/tools/flow" --out-dir ./workspace/ego-rounds --execute

# 单 TaskSpace 多 Tab 并行波次（自动限制并发 Tab <= 5）
python scripts/ego_wave_bridge.py emit-wave --space "gflow-wave-01" --manifest ./workspace/waves/wave_01_manifest.json --max-tabs 3 --out-dir ./workspace/ego-rounds --execute

# 带浏览器 Cookie 的缺失资产补下（弥补 gflow download 仅支持视频的缺口）
python scripts/ego_wave_bridge.py emit-harvest --space "gflow-wave-01" --urls-json ./workspace/missing_urls.json --save-dir ./workspace/outputs --out-dir ./workspace/ego-rounds --execute

# 一键 0 额外积分捞回 Google Flow 项目里因回包超时未入本地库的已扣费视频
python scripts/ego_wave_bridge.py emit-flow-recover --project-id "<FLOW_PROJECT_UUID>" --index 0 --out-mp4 ./workspace/outputs/recovered.mp4 --execute

# 任务全部完成后销毁本轮 TaskSpace
python scripts/ego_wave_bridge.py emit-finish --space "gflow-wave-01" --out-dir ./workspace/ego-rounds --execute
```

### 4. 统一后处理、零积分超分与 Contact Sheet 质检

```powershell
# 统一归档校验 + 可选 0 积分 1080p 视频导出 / 2k 图片超分
python scripts/wave_postprocess.py ./workspace/outputs/wave_01_result.json --out-dir ./workspace/final --upscale-video-1080p --report-json ./workspace/final/wave_01_report.json

# 批量视频/图像体检 + 抽帧接触表长图 + 结构化 JSON 审片报告
python scripts/qc_contact_sheet.py ./workspace/final --time 2.0 --cols 4 --out ./workspace/final/qc_contact_sheet.jpg --audit-json ./workspace/final/qc_audit.json
```

### 5. 独立专业音频与配乐卡点成片（完全离线 0 费用 + 可选 BYOK Suno）

```powershell
# 分析任意本地音频/视频的 BPM、Drop、重拍点并导出卡点剪辑表与剪映/PR .srt 标记
python scripts/audio_beat_analyzer.py ./bgm.mp3 --min-clip 2.0 --max-clip 4.5 --srt-markers ./bgm_markers.srt

# 把波次产出的视频文件夹按 BGM 节拍自动卡点混剪为 1080p 成片（支持 xfade 转场、多句定时原声闪避、自定义字体字幕与片尾落版卡）
python scripts/audio_workbench.py beat-cut ./workspace/final \
  --bgm ./bgm.mp3 \
  --out ./workspace/deliverables/highlight_1080p.mp4 \
  --size 1920x1080 --xfade 0.35 --polish \
  --voices-json examples/voices_timeline.example.json \
  --auto-ass --fonts-dir ./fonts --top-tag "ACT 01 | 周目一" \
  --end-card-title "项目主标题" --end-card-sub "第一幕 · 终"

# 单独混音：口播 + BGM 自动闪避混音（人声开口自动压低背景乐，输出 -14 LUFS）
python scripts/audio_workbench.py mix --video ./workspace/deliverables/highlight_1080p.mp4 --voice ./narration.mp3 --bgm ./bgm.mp3 --out ./workspace/deliverables/final_mixed.mp4

# 可选：BYOK Suno 兼容定制配乐生成 + 自动节拍分析（零供应商锁定）
python scripts/audio_workbench.py suno --title "Epic Trailer" --style "cinematic hybrid electronic, 130 bpm" --prompt "[Intro] Pulse\n[Drop] Drums" --instrumental --out-dir ./workspace/music --analyze
```

### 6. 发布前隐私脱敏审计与一键打包分享 ZIP

```powershell
# 扫描所有待发文件，确保 0 密钥、0 个人邮箱、0 本机绝对路径泄露，并打包干净的分发 ZIP
python scripts/package_release.py . --out-zip ./dist/ego-gflow-wave-automation-v1.0.0.zip
```

---

## 目录结构

```text
ego-gflow-wave-automation/
├── README.md                                  # 项目说明、架构图、模型速查与命令行用法
├── SKILL.md                                   # Agent Skill 主指令（双引擎路由、波次与音画卡点铁律）
├── LICENSE                                    # MIT 开源协议
├── requirements.txt                           # Python 依赖（Pillow / numpy / requests）
├── config.example.json                        # 默认波次/预算/模型/音频配置模板（零密钥）
├── .gitignore                                 # 忽略运行产物、输出媒体、分发包与敏感文件
├── examples/
│   ├── wave_image_manifest.example.json       # Nano Banana 生图波次示例
│   ├── wave_video_manifest.example.json       # Omni 1.2 / Veo Lite 视频波次示例
│   └── voices_timeline.example.json           # 多句定时原声对白与字幕时间轴示例
├── references/
│   ├── gflow-platform-catalog.md              # gflow 全模型/MCP工具/积分规则与 RFC 9457 状态机
│   ├── ego-lite-wave-playbook.md              # ego(lite) v2.2.1/v2.3+ 波次调度与 Windows .mjs 实战规范
│   ├── worker-templates.md                    # 输入/输出 JSON 契约 + 波次执行/对账模板
│   ├── prompt-engineering-playbook.md         # Nano Banana / Omni 1.2 / Veo 3.1 提示词避坑手册
│   └── audio-beat-sync-playbook.md            # 独立音频、BPM/Drop 卡点剪辑、闪避混音与 BYOK Suno 手册
└── scripts/
    ├── check_env.py                           # 一键零扣费环境体检
    ├── wave_splitter.py                       # 波次切片 + 前置静态参数与退役模型校验
    ├── gflow_wave_runner.py                   # gflow 波次执行器（预算保护 + 防重扣断点续跑）
    ├── ego_wave_bridge.py                     # ego(lite) v2.2.1/v2.3+ .mjs 脚本生成与执行桥接器
    ├── wave_postprocess.py                    # 统一归档/校验/视频恢复/零积分超分与重试清单导出
    ├── qc_contact_sheet.py                    # 批量媒体体检 + Contact Sheet 接触表质检
    ├── audio_beat_analyzer.py                 # 离线 FFmpeg+NumPy 节拍/BPM/Drop 分析与卡点剪辑表生成
    ├── audio_workbench.py                     # 独立专业音频工作台（抽音/闪避混音/自动卡点混剪/分轨/Suno）
    └── package_release.py                     # 发布前隐私脱敏审计与分享 ZIP 打包脚本
```

---

## 致谢与免责声明

- **作者**：[Cyaim](https://github.com/Cyaim)
- **致谢**：波次调度与质检思路受开源社区多模态 AI Agent 批产实践启发，结合 [ego(lite)](https://github.com/citrolabs/ego-lite) 与 `gflow` 从零重构而成。
- **免责声明**：本项目为社区开源的 AI Agent 自动化 Skill 与工程脚本集合，与 Google / Citro Labs 无官方隶属关系；使用前请通过官方渠道安装 `gflow` 与 `ego(lite)` 并遵守相应平台服务条款。本仓库不含任何真实 API Key、账号凭据、Cookie 或第三方二进制文件。
