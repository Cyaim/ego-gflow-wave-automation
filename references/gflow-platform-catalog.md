# gflow（Google Flow）全能力、模型矩阵与防重扣协议手册

本文档整理自本机 `gflow` CLI 与 `gflow` MCP Server（33 个工具）的实测契约，确保 Agent 在波次调度中**一次选对模型、严守预算上限、绝不重复扣费**。

---

## 一、核心原则：MCP 优先，CLI 兜底

- **在已挂载 `gflow` MCP 的 Agent 会话中**：优先直接调用 `gflow_*` MCP 工具，不要用 shell 绕回执行 `gflow ...` 命令。
- **在终端无人值守批处理 / 无 MCP 环境**：使用 `<SKILL_DIR>/scripts/gflow_wave_runner.py` 调度 `gflow ... --json`。
- **交互式登录例外**：`gflow auth login --browser chrome` 仅支持 CLI 交互；非交互零扣费探活统一走 `gflow_auth_status` / `gflow auth status --json`。

---

## 二、模型全矩阵（含退役检查）

> 每次大批量生成前建议调用 `gflow_list_models`（或 `gflow models list --json`）确认实时 `retires_on`，优先选用 `retires_on: null` 的活跃模型。

### 1. 图像模型（0 Flow 视频积分，走每日图像配额）

| 模型别名（CLI / MCP） | Flow 菜单标签 | 参考图上限 | 支持画幅 | 单次数量 | 适用场景 |
| :--- | :--- | :---: | :--- | :---: | :--- |
| **`nano2`**（`nano2.1`/`nano-2.1`） | Nano Banana 2.1（默认） | **10 张** | `1:1`, `9:16`, `16:9`, `4:3`, `3:4` | `1–4` | 日常主力生图与多图融合 |
| **`nano-pro`** | Nano Banana Pro | **10 张** | 同上 | `1–4` | 商业高精度海报、精细质感 |
| **`nano2-lite`** | Nano Banana 2 Lite | **3 张** | 同上 | `1–4` | 极速试稿、低延迟高吞吐批产 |
| ~~`image4`~~（已下线菜单） | Imagen 4 | 3 张 | 同上 | `1–4` | `flow.google.com` 新编排器未移植，不推荐 |

- **图像超分**：`gflow_upscale_image` / `gflow image upscale`
  - `scale="2k"`：消耗图像配额，**0 Flow 视频积分**（Pro/Plus 账号可用）；
  - `scale="4k"`：需 Ultra 订阅且费用未定，**不可未经用户同意自动开启**。

### 2. 视频模型（消耗 Flow 视频积分，必传 `max_credits`）

| 模型别名（CLI / MCP） | 活跃状态 | 参考上限（图+角色） | 支持时长（秒） | 支持分辨率 | 支持模式与说明 |
| :--- | :---: | :---: | :--- | :--- | :--- |
| **`omni-1.2-flash`**（`omni-1.2`） | **活跃（推荐）** | **7** | `3–15`（逐秒；带 `end_frame` 最多 `10s`） | `360p`, `720p` | 主力全能模型；`video edit` 专用 Omni 系列 |
| **`veo-lite`** | **活跃（推荐）** | **3** | `4`, `6`, `8` | Flow 默认 | 性价比最高，`i2v` 默认主力 |
| **`veo-lite-lp`** | **活跃** | **3** | `4`, `6`, `8` | Flow 默认 | 低优先级排队，省额长批适用 |
| ~~`omni-flash`~~ | 退役 (`2026-12-07`) | 7 | `4, 6, 8, 10` | `360p`, `720p` | 避免使用 |
| ~~`veo-fast`~~ | 退役 (`2026-12-07`) | 3 | `4, 6, 8` | Flow 默认 | 避免使用 |
| ~~`veo-quality`~~ | 退役 (`2026-12-07`) | 0（不支持 r2v） | `4, 6, 8` | Flow 默认 | 避免使用 |

- **画幅限制**：视频**仅支持 `9:16`（竖屏）或 `16:9`（横屏）**，不支持 `1:1` / `4:3` / `3:4`。
- **视频超分 / 导出**：`gflow_upscale_video` / `gflow video upscale`
  - `1080p` / `720p` / `270p`（GIF）：**实测 0 积分**（注意：部分 `omni-1.2-flash` 片段菜单可能不提供 `1080p`，会返回 `exit 22` 列出可用档位）；
  - `4k`：仅 Ultra 支持且消耗约 50 积分，必须经用户显式确认。

---

## 三、33 个 MCP 工具分组速查

1. **零扣费探活与发现**：`gflow_auth_status`、`gflow_get_credits`、`gflow_list_models`、`gflow_list_tools`、`gflow_list_projects`、`gflow_usage_stats`、`gflow_doctor_composer`。
2. **生图与视频生成**：`gflow_generate_image`、`gflow_generate_video`（`t2v` / `i2v` / `r2v`）、`gflow_extend_video`、`gflow_edit_video`、`gflow_movie_run`（多场景 `movie.toml` 断点续跑）。
3. **资产、角色与恢复**：`gflow_character_list` / `gflow_character_show` / `gflow_character_create` / `gflow_character_voices`、`gflow_check_media`、`gflow_download_media`（仅恢复视频，0 积分）、`gflow_media_trash` / `gflow_media_restore`。
4. **免费后期与超分**：`gflow_upscale_image`（2k 免费）、`gflow_upscale_video`（1080p/720p/270p 免费）、`gflow_video_assemble`、`gflow_video_captions`、`gflow_video_transcribe`、`gflow_narrate`。
5. **Agent 指令与反馈**：`gflow_instructions_*`、`gflow_feedback`。

---

## 四、`flow.google.com` 硬约束与必避坑

1. **互斥输入校验（直接拒绝，exit 2）**：
   - `initial_frame` / `end_frame`（`i2v` 模式）**绝不可**与 `reference_images` / `reference_entities`（`r2v` 模式）混用。
   - `end_frame` 必须搭配 `initial_frame`。
   - 对本地视频加参考图编辑必须走 `gflow_edit_video`（`gflow video edit`），不能把视频文件放进 `r2v` 的 `reference_images`。
2. **角色实体配对铁律**：
   - 生图可在提示词写 `@CharacterName`，或传 `reference_entities` + `reference_entity_names`；
   - 视频仅 `r2v` 支持角色（`t2v` 带角色会报 `exit 36`，`i2v` 无此参数），且 `reference_entities` 与 `reference_entity_names` 必须**按顺序 1 对 1 配对**。
3. **同项目 UUID 作用域**：
   - 复用 Flow 库里的媒体 UUID 时，必须传入对应的 `--project <project_id>`，且该 UUID 需在同项目内已入库并含 caption，否则报 `exit 36`。
4. **长视频超时避坑（MCP）**：
   - `gflow_generate_video` / `gflow_movie_run` 默认 `wait=true` 可能超过客户端超时；批量视频波次建议传 `wait=false`，用返回 `task_id` 轮询 `tasks/get`（注意：已提交给 Flow 后 `tasks/cancel` 无法撤销服务端扣费）。
5. **图片部分保存（exit 80）**：
   - `count > 1` 生图偶发部分下载失败时，返回 `partial: true` 与 `missing_media_ids`。由于 `gflow_download_media` 仅支持恢复视频，此时交由 **`ego(lite)` 浏览器引擎** 打开该项目并用 `page.fetch({ saveAs })` 补下缺失图片！

---

## 五、RFC 9457 错误信封与防重扣状态机

每次失败都必须检查 `isError`（MCP）或 `status == "fail"`（CLI），并按 `error.charged` 与 `error.next_action` 决策：

| `charged` | `next_action` | 典型退出码（Legacy / Mode 2） | 波次调度动作 |
| :---: | :--- | :--- | :--- |
| `no` | `retry` | `6`/`42`, `15` | 记入安全重试清单，下一轮直接重试 |
| `no` | `retry_after` | `4`/`40`（限流） | 暂停 `retry_after` 秒（或加大 `--jitter`）后重试 |
| `no` | `reauth` | `3`/`8`, `12`, `14`, `38` | 立即停波，请用户执行 `gflow auth login --browser chrome` |
| `no` | `fix_input` | `2`, `5`/`41`, `17`, `45` | 停止该条（不阻断其他条），修参数/提示词/请用户确认 `max_credits` |
| `no` | `wait` | `10`（WAF 403）, `11`（Profile 锁）, `37`（余额不足） | 冷却或等锁释放，切勿高频死循环 |
| **`maybe` / `yes`** | **`reconcile`** | `7`/`43`, `9`/`44`, `22` | **严禁自动重发！** 立即标记 `RECONCILE_REQUIRED`，先查 `gflow_check_media` / `gflow data list` / Flow 网页端对账 |
| `yes`（部分） | `partial` | `80` | 视频用 `gflow_download_media` 零费找回；图片用 `ego(lite)` 补下；`movie run` 同 `run_id` 重跑只下载已扣费场景 |
