---
name: ego-gflow-wave-automation
description: >-
  Dual-engine AI Agent Skill for batch image, video, and beat-synced audio wave production using
  (1) gflow (Google Flow MCP / CLI: Nano Banana 2.1 / Pro / 2 Lite image generation,
  Omni 1.2 Flash / Veo 3.1 Lite video generation, credit caps, free 1080p/2k upscale,
  RFC 9457 bill-safe reconciliation),
  (2) ego(lite) / ego-browser (TaskSpace isolation, multi-Page parallel waves,
  semantic @N snapshots, cookie-authenticated page.fetch downloads, human handOff), and
  (3) standalone offline FFmpeg + NumPy beat/BPM/Drop analysis, beat-synced auto montage,
  sidechain-ducking voice+BGM mixing, optional Demucs stem separation, and BYOK Suno API.
  Use when the user asks for 批量生图、批量生视频、波次调度、配乐卡点、BPM分析、自动卡点混剪、
  人声闪避混音、音频分轨、gflow、Google Flow、Nano Banana、Veo、Omni、ego-lite、ego-browser
  浏览器自动化，或需要带预算保护和自动 Contact Sheet 质检的多模态批量生产流程。
---

# ego(lite) + gflow 双引擎波次自动化生产 Skill

> **By [Cyaim](https://github.com/Cyaim)** · GitHub：[Cyaim/ego-gflow-wave-automation](https://github.com/Cyaim/ego-gflow-wave-automation)

本 Skill 将「**波次调度（Wave Scheduling）**」与「**双引擎分工**」结合：
- **引擎 1 · `gflow`（Google Flow MCP / CLI）**：负责生图（Nano Banana 2.1 / Pro / 2 Lite，0 Flow 积分）、视频生成/编辑/续生（Omni 1.2 Flash / Veo 3.1 Lite）、多场景影片（`movie run`）、免费 1080p 视频导出与 2k 生图超分。
- **引擎 2 · `ego(lite)`（`ego-browser` v2.3.1）**：作为浏览器执行层，负责需要复用用户已登录 Chrome 状态、可视化巡检 Flow 项目、补下 `missing_media_ids` 缺失图片、处理登录/验证人工接管（`handOff()`），或驱动其他网页端多模态平台的多 Tab 并行波次。

> **路径说明**：本文中的 `scripts/...` 与 `references/...` 均指本 Skill 根目录下的相对路径（`<SKILL_DIR>/...`）。在用户业务工作区执行脚本时，请自动解析为本 Skill 的实际绝对路径。

---

## 零、首次启动与前置安全路由（MANDATORY FIRST STEP）

1. **确认执行路径（首次会话必确认，选定后会话内沿用）**：
   - **纯 `gflow` 生图/视频批量生产（默认推荐）**：
     - 若当前 Agent 已挂载 `gflow` MCP 工具（如 `gflow_auth_status`、`gflow_list_models`、`gflow_generate_image`、`gflow_generate_video`），**必须优先直接调用 MCP 工具**，不要绕回 shell 执行 `gflow` CLI（符合 `gflow` 官方协议）。
     - 若需要无人值守在终端跑长队列波次（或当前客户端未挂载 `gflow` MCP），使用 `<SKILL_DIR>/scripts/gflow_wave_runner.py`。
   - **混合模式（`gflow` 生成 + `ego(lite)` 浏览器辅助）**：用 `gflow` 跑批量生成，遇到 `missing_media_ids` 图片找回、`flow.google.com` UI 限制（`exit 36`）或可视化挑选素材时，立即切由 `ego(lite)` 的 `TaskSpace` 接手。
   - **纯 `ego(lite)` 浏览器波次模式**：当用户指定驱动某个网页 UI（如 `flow.google.com` 网页端、`gemini.google.com` 或其他自定义创作台）执行多 Tab 并发波次时使用；**执行前必须先运行一次 `ego-browser skill`** 以确认本机安装的 `ego(lite)` 版本与规范。

2. **花钱前的铁律预检（零扣费）**：
   - 调用任何会消耗积分的**视频生成 / 视频续生 / 视频编辑 / 4K 超分 / `movie run`** 前，必须：
     1. 先做认证预检：`gflow_auth_status`（或 `gflow auth status --json`）；
     2. 查询当前余额与活跃模型：`gflow_get_credits` + `gflow_list_models`（跳过 `retires_on` 已过期的旧模型，优先选用 `omni-1.2-flash` / `veo-lite` / `nano2`）；
     3. 向用户明确预计生成的条数、模型与单波/总计 **`max_credits` 预算上限**，获得确认后再提交，**绝不擅自调高 `max_credits`**。
   - 纯生图（`nano2` / `nano-pro` / `nano2-lite`）与 `2k` 图像超分、`1080p/720p` 视频导出消耗 0 Flow 视频积分（生图走每日图像配额），但大批量生成前仍应先做静态清单校验。

---

## 一、七大波次调度黄金铁律

### 铁律 1：先写静态清单并做前置静态体检，再拆波次
- 在发起任何生成前，先把全部任务写成结构化 JSON（格式见 `examples/` 与 [references/worker-templates.md](./references/worker-templates.md)），并运行：
  ```bash
  python "<SKILL_DIR>/scripts/wave_splitter.py" tasks.json --wave-size 3 --out-dir ./waves
  ```
- 前置校验会自动拦截：`initial_frame` 与 `reference_images`/`reference_entities` 互斥、`end_frame` 缺 `initial_frame`、`reference_entities` 与 `reference_entity_names` 数量不配对、视频使用非法 `1:1` 比例、已退役模型（`omni-flash`/`veo-fast`/`veo-quality`）、以及本地参考图路径不存在等低级错误。

### 铁律 2：控制波次并发规模 + 加防风控抖动（Jitter）
- **生图波次（Nano Banana）**：建议 **3–5 条/波**（单条 `count` 可 1–4 张），提交间隔加 `1–3` 秒抖动。
- **视频波次（Omni 1.2 Flash / Veo Lite）**：建议 **2–3 条/波**，提交间隔加 `2–5` 秒抖动；单次 `gflow` MCP 视频调用可能耗时数分钟，建议传 `wait=false` 入队后通过 `tasks/get` 轮询，避免客户端工具超时。
- **`ego(lite)` 浏览器波次**：严格遵守 `ego-browser` 硬上限——**同一个 `TaskSpace` 内同时打开的 `Page` 不超过 5 个**（推荐 **2–3 Tab/波** 并发），用完的 Tab 立即 `page.close()`，任务全部结束必须在新一轮调用 `await task.finish({ keep: [] })`。

### 铁律 3：绝不自动重发账单状态不明的任务（`charged: maybe / yes`）
- `gflow` 的每次失败均返回 RFC 9457 错误信封（含 `charged`、`next_action`、`retryable`、`operation_id`、`docs`）。
- **严格按 `next_action` 分流**：
  - `retry` / `retry_after` 且 `charged == "no"`：安全自动重试（等待 `retry_after` 秒后再试）；
  - `reauth`：立即暂停，提示用户在终端执行 `gflow auth login --browser chrome`（或在 `ego(lite)` 调用 `await task.handOff()` 请用户手动登录），**绝不索要账号密码**；
  - `fix_input`（如内容审查 `ContentPolicyError` 或 `CreditCapExceededError`）：只把失败条目剥离进 `retry_manifest.json`，改写提示词或由用户确认预算后单独重跑；
  - **`reconcile` 或 `charged` 为 `maybe` / `yes`**：**严禁自动重提！** 先查 `gflow_check_media` / `gflow data list` 或派 `ego(lite)` 打开 Flow 项目页核对是否已经成片扣费；若本地库已有 `media_id`，视频调用 `gflow_download_media`（0 积分）；若本地库无记录但云端已扣费成片，直接运行 `ego_wave_bridge.py emit-flow-recover --project-id <uuid> --index 0 --out-mp4 <path> --execute`（0 额外积分）捞回；缺失图片调用 `ego_wave_bridge.py emit-harvest` 补下。

### 铁律 4：严格遵守 `flow.google.com` 同项目作用域与角色配对规则
- 在 `flow.google.com` 账号上复用已入库的图像 UUID（`i2i --ref`、`video i2v` 首尾帧、`extend`、`edit`）时，必须传同一个 `--project <project_id>`；跨项目或未带字幕描述的 UUID 会报 `exit 36`。
- 角色引用规则：
  - **生图**：在提示词中用 `@CharacterName` 或传配对的 `reference_entities` + `reference_entity_names`；
  - **视频**：**仅 `r2v` 模式支持角色引用**（`t2v` 带角色会被拒，`i2v` 不支持角色），且 `reference_entities` 必须与 `reference_entity_names` **1 对 1 顺序配对**；
  - **编辑已有本地视频 + 参考图**：必须走 `gflow_edit_video`（`gflow video edit`），不可塞进 `r2v` 的 `reference_images`。

### 铁律 5：`ego(lite)` 必须按 Windows 安全 `.mjs` 模式运行，严禁当 Playwright 写
- `ego-browser` **不是 Playwright**：只使用官方 `TaskSpace` / `Page` / `FileChooser` / `mouse` / `keyboard` API（禁止假定 `locator()`、`getByRole()`、`context()`、`route()` 存在）。
- **Windows PowerShell 铁律**：严禁使用 heredoc 或在 `-e` 里写双引号/中文字符！始终用 `<SKILL_DIR>/scripts/ego_wave_bridge.py` 生成 UTF-8 编码的 `.mjs` 文件，再通过 `ego-browser nodejs -e "await import('file:///C:/.../round-01.mjs')"` 执行；脚本内所有路径必须为**正斜杠绝对路径**（`ego-browser` 不继承 shell 当前目录和环境变量）。

### 铁律 6：带 Cookie 鉴权的网页产物用 `page.fetch({ saveAs })` 直接落盘
- 在 `ego(lite)` 浏览器波次里下载 Google Flow / Gemini 生成的图或视频时，不要把需要登录态的 URL 丢给裸 Python `requests.get`（会 403）。
- 统一使用 `await page.fetch(url, { saveAs: "C:/abs/path/out.png" })` 或 `page.waitForEvent("download")` + `await download.saveAs(...)` 直接在浏览器上下文内保存，并把 `local_path` 写入 `wave_N_result.json`。

### 铁律 7：每波结束必跑后处理归档 + `qc_contact_sheet.py` 质检，成片阶段直通音画卡点混剪
- 每波完成产出 `wave_N_result.json` 后，立刻执行本地确定性后处理与质检：
  ```bash
  python "<SKILL_DIR>/scripts/wave_postprocess.py" ./outputs/wave_01_result.json --out-dir ./final --report-json ./final/wave_01_report.json
  python "<SKILL_DIR>/scripts/qc_contact_sheet.py" ./final --time 2.0 --cols 4 --out ./final/qc_contact_sheet.jpg --audit-json ./final/qc_audit.json
  ```
- 用 `read_file` 查看 `qc_contact_sheet.jpg` 确认画面无崩坏、无错比例、无 `[NO AUDIO]` 异常后，再决定是否放行下一波或执行零积分 `1080p` / `2k` 超分。
- 全部素材通过质检后，如需配乐卡点成片、多句原声闪避混音、自定义字体 ASS 字幕烧录与片尾落版卡，按 [references/audio-beat-sync-playbook.md](./references/audio-beat-sync-playbook.md) 运行 `audio_beat_analyzer.py` + `audio_workbench.py`（`beat-cut --xfade --polish --voices-json --auto-ass --end-card-title` / `mix` / `extract` / `separate` / `suno`）。

---

## 二、双引擎波次决策流

```mermaid
flowchart TD
    S["收到批量生图 / 生视频任务"] --> P["1. 写任务清单 & 运行 wave_splitter.py<br/>静态校验 + 按 2-5 条切片"]
    P --> E{"选择执行引擎"}

    E -- "引擎 1: gflow 主力<br/>(Nano Banana / Omni 1.2 / Veo Lite)" --> G0["零扣费预检: auth_status + get_credits + list_models"]
    G0 --> G1{"视频/4K 扣积分任务?"}
    G1 -- 是 --> G2["向用户确认条数与 max_credits 上限"]
    G1 -- 否 --> G3["逐波执行 (MCP优先 / 或 gflow_wave_runner.py)"]
    G2 --> G3
    G3 --> G4{"返回错误信封?"}
    G4 -- "charged=maybe/yes 或 reconcile" --> REC["严禁重发! 先 check_media / data list<br/>缺视频→download_media; 缺图→ego(lite)补下"]
    G4 -- "charged=no & retryable" --> RET["记入 retry_manifest.json 隔离重试"]
    G4 -- "全部成功" --> POST["wave_postprocess.py 归档 + 可选0积分超分"]

    E -- "引擎 2: ego(lite) 浏览器波次<br/>(Flow UI / Gemini网页 / 补下缺失图)" --> B0["先跑 ego-browser skill 确认版本"]
    B0 --> B1["ego_wave_bridge.py 生成 UTF-8 .mjs<br/>单 TaskSpace + 2-3 Tab 并行 (<=5)"]
    B1 --> B2{"遇到登录 / 验证码?"}
    B2 -- 是 --> B3["await task.handOff() 交由人工操作<br/>完成后 takeOverTaskSpace() 继续"]
    B2 -- 否 --> B4["page.fetch({saveAs}) 落盘 → 写 wave_result.json"]
    B3 --> B4
    B4 --> B5["新一轮调用 task.finish({keep: []})"]
    B5 --> POST

    REC --> POST
    RET --> POST
    POST --> QC["qc_contact_sheet.py 体检 + 接触表质检 → 放行下一波"]
```

---

## 三、配套脚本与参考文档索引

- **`gflow` 全能力、模型与 RFC 9457 错误处理手册**：[references/gflow-platform-catalog.md](./references/gflow-platform-catalog.md)
- **`ego(lite)` v2.3.1 浏览器波次与 Windows `.mjs` 实战手册**：[references/ego-lite-wave-playbook.md](./references/ego-lite-wave-playbook.md)
- **波次输入/输出契约与执行模板库**：[references/worker-templates.md](./references/worker-templates.md)
- **Nano Banana / Omni 1.2 / Veo 3.1 提示词与角色一致性避坑手册**：[references/prompt-engineering-playbook.md](./references/prompt-engineering-playbook.md)
- **独立专业音频与配乐卡点链路手册**：[references/audio-beat-sync-playbook.md](./references/audio-beat-sync-playbook.md)
- **环境零扣费体检脚本**：[scripts/check_env.py](./scripts/check_env.py)
- **波次切片与静态校验脚本**：[scripts/wave_splitter.py](./scripts/wave_splitter.py)
- **`gflow` 波次执行器（预算上限 + 幂等续跑）**：[scripts/gflow_wave_runner.py](./scripts/gflow_wave_runner.py)
- **`ego(lite)` `.mjs` 桥接脚本生成器**：[scripts/ego_wave_bridge.py](./scripts/ego_wave_bridge.py)
- **统一后处理与零积分超分脚本**：[scripts/wave_postprocess.py](./scripts/wave_postprocess.py)
- **批量媒体体检与 Contact Sheet 质检脚本**：[scripts/qc_contact_sheet.py](./scripts/qc_contact_sheet.py)
- **音频节拍 / BPM / Drop 与卡点剪辑表分析脚本**：[scripts/audio_beat_analyzer.py](./scripts/audio_beat_analyzer.py)
- **专业音频工作台（抽音 / 闪避混音 / 卡点混剪 / 分轨 / BYOK Suno）**：[scripts/audio_workbench.py](./scripts/audio_workbench.py)
- **发布前隐私脱敏审计与一键打包 ZIP 脚本**：[scripts/package_release.py](./scripts/package_release.py)
