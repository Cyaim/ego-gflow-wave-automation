# 波次输入/输出契约与执行模板库

本文档定义 `ego(lite) + gflow` 双引擎共用的 **Manifest 输入契约**、**Result 输出契约**，以及 **MCP 波次 / `ego(lite)` 多 Tab 波次 / 断点对账** 三类标准执行模板。

---

## 模板 0：波次输入契约（`wave_N_manifest.json`）

所有大批量任务均先写成如下 JSON 数组，经 `scripts/wave_splitter.py` 校验并切片：

```json
[
  {
    "id": "IMG01",
    "kind": "image",
    "output_filename": "IMG01_hero_16x9.png",
    "model": "nano2",
    "aspect": "16:9",
    "count": 2,
    "project": null,
    "project_name": "demo-batch-01",
    "reference_images": [],
    "reference_entities": [],
    "reference_entity_names": [],
    "prompt": "完整精确生图提示词，引用已保存角色可用 @HeroName..."
  },
  {
    "id": "VID01",
    "kind": "video",
    "mode": "i2v",
    "output_filename": "VID01_hero_dolly.mp4",
    "model": "omni-1.2-flash",
    "aspect": "16:9",
    "duration": 6,
    "resolution": "720p",
    "max_credits": 50,
    "initial_frame": "./outputs/IMG01_hero_16x9.png",
    "end_frame": null,
    "prompt": "缓慢推镜头，人物自然呼吸微动，电影质感 24fps，无字幕无水印。"
  },
  {
    "id": "VID02",
    "kind": "video",
    "mode": "r2v",
    "output_filename": "VID02_char_react.mp4",
    "model": "omni-1.2-flash",
    "aspect": "16:9",
    "duration": 6,
    "max_credits": 50,
    "project": "existing-project-uuid",
    "reference_images": ["./refs/stage_bg.jpg"],
    "reference_entities": ["entity-uuid-01"],
    "reference_entity_names": ["HeroName"],
    "prompt": "@HeroName 站在舞台中央微笑挥手，温暖逆光，真实肤质，无字幕。"
  }
]
```

支持的 `kind` 取值：
- `"image"`：对应 `gflow_generate_image` / `gflow image generate`
- `"video"`：对应 `gflow_generate_video` / `gflow video generate`（`mode`: `t2v` / `i2v` / `r2v`）
- `"video_extend"`：对应 `gflow_extend_video` / `gflow video extend`（需填 `source` 与可选 `duration` 3–10s）
- `"video_edit"`：对应 `gflow_edit_video` / `gflow video edit`（需填 `source` 本地视频 + 可选 0–5 张 `reference_images`，默认 `omni-1.2`）

---

## 模板 1：波次输出契约（`wave_N_result.json`）

无论是 `gflow_wave_runner.py`、Agent 调 `gflow` MCP，还是 `ego(lite)` 浏览器收割脚本，均输出同一结构供 `scripts/wave_postprocess.py` 消费：

```json
[
  {
    "id": "IMG01",
    "kind": "image",
    "engine": "gflow-cli",
    "status": "SUCCESS",
    "output_filename": "IMG01_hero_16x9.png",
    "local_path": "C:/work/outputs/IMG01_hero_16x9.png",
    "local_paths": [
      "C:/work/outputs/IMG01_hero_16x9_1.png",
      "C:/work/outputs/IMG01_hero_16x9_2.png"
    ],
    "media_ids": ["media-uuid-01", "media-uuid-02"],
    "missing_media_ids": [],
    "project": "project-uuid",
    "charged": "no",
    "next_action": null,
    "retryable": false,
    "operation_id": null,
    "error": null
  }
]
```

关键状态枚举：
- `SUCCESS`：全部输出已落盘且校验通过；
- `PARTIAL`：部分文件已保存但含 `missing_media_ids`（视频走 `gflow download`，图片走 `ego(lite)` `emit-harvest`）；
- `RECONCILE_REQUIRED`：`charged` 为 `"maybe"` 或 `"yes"`，或 `next_action == "reconcile"` —— **严禁自动重发**，必须人工或对账脚本核查；
- `FAILED`：`charged == "no"` 的明确失败，可按 `next_action`（`retry`/`retry_after`/`fix_input`/`reauth`）处理。

---

## 模板 2：`gflow` MCP 波次执行指令（适用于已挂载 `gflow` MCP 的 Agent）

```text
Execute Wave <N> from `<abs/path/to/wave_N_manifest.json>` using registered `gflow_*` MCP tools (do NOT shell out to `gflow` CLI).

Pre-flight (credit-free):
1. Call `gflow_auth_status`. If not authenticated, STOP and ask the user to run `gflow auth login --browser chrome`.
2. Call `gflow_list_models` and `gflow_get_credits`. Confirm all requested models have `retires_on: null`.
3. For any video/4K job, confirm total job count and `max_credits` cap with the user BEFORE submitting.

Wave execution:
- Read `<wave_N_manifest.json>` verbatim.
- For images: call `gflow_generate_image` (zero Flow video credits; `out_file` must stay inside `GFLOW_CLI_OUTPUT_DIR`).
- For videos: call `gflow_generate_video` (or `gflow_extend_video` / `gflow_edit_video`) WITH `max_credits` set and `wait=false` to avoid MCP tool timeout; poll `tasks/get` until terminal status (`completed`).
- Branch strictly on `isError`:
  - If `charged` is `maybe` or `yes` (or `next_action == "reconcile"`): DO NOT resend. Record `RECONCILE_REQUIRED` + `operation_id` and run `gflow_check_media` / inspect project first.
  - If `missing_media_ids` is non-empty: for videos call `gflow_download_media`; for images hand off recovery to `ego(lite)` (`ego_wave_bridge.py emit-harvest`).
- Write `<wave_N_result.json>` matching Template 1, then run `wave_postprocess.py` and `qc_contact_sheet.py`.
```

---

## 模板 3：`ego(lite)` 浏览器多 Tab 波次指令（适用于可视化操作 / 缺失图补下）

```text
Execute Browser Wave <N> using `ego-browser` (ego-lite v2.3.1).

Rules:
1. Run `ego-browser skill` first if not already read in this session.
2. Generate UTF-8 `.mjs` scripts via `python "<SKILL_DIR>/scripts/ego_wave_bridge.py" ...` (NEVER use PowerShell heredoc or Chinese in `-e`).
3. Use ONE TaskSpace (`gflow-wave-<batch>`), max 3 concurrent Pages (hard limit <= 5).
4. If redirected to Google Sign-In / CAPTCHA / account chooser, call `await task.handOff()`, stop the round, and ask the user to sign in manually. After user confirmation, resume with `await takeOverTaskSpace(...)`.
5. Save cookie-protected images/videos directly via `await page.fetch(url, { saveAs: "<abs_path>" })` or `download.saveAs("<abs_path>")`.
6. Emit `<wave_N_result.json>` matching Template 1.
7. Once all waves finish cleanly, start a final round calling `await task.finish({ keep: [] })`.
```

---

## 模板 4：超时 / 账单不明断点对账 SOP

当某条任务返回 `RECONCILE_REQUIRED`（或波次中断）时，按以下顺序对账，**零重复扣费**：
1. **本地目录核查**：运行 `gflow data list --json`（或 `gflow generations list videos` / `images`）查最新记录是否已生成 `media_id`；
2. **远程状态探查**：对有 `media_id` 的视频调用 `gflow_check_media`（0 积分）；若远端已完成但本地无文件，调用 `gflow_download_media`（0 积分）；
3. **项目网页目视核查**：若 `gflow` 侧无记录但 `charged == "maybe"`，用 `ego_wave_bridge.py emit-probe --url "https://labs.google/fx/tools/flow"` 打开该项目核对是否已出片；已出片则直接用 `emit-harvest` 落盘，确认未提交扣费才将其放入 `retry_manifest.json`。
