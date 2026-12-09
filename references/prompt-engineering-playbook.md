# Nano Banana / Omni 1.2 / Veo 3.1 提示词与角色一致性避坑手册

面向 `gflow`（Google Flow）生图与视频波次生产，重点解决**角色漂移、画面比例错乱、口播僵硬、安全过滤误伤**四大高频返工原因。

---

## 一、参考图与角色资产准备规范

1. **单主体干净构图**：输入给 `nano2` / `nano-pro` 或 `r2v` 的参考图务必裁剪掉多余路人、平台水印、字幕条与杂乱 UI，先用 `qc_contact_sheet.py` 对输入参考图拼一张接触表肉眼过检再开跑。
2. **区分“复用角色”与“一次性参考图”**：
   - 多镜头长期复用同一人物：优先在 Flow 项目中保存为 `CHARACTER` 实体（`gflow_character_list` 查 ID 和名称），生图在提示词里用 `@CharacterName`，视频用 **`r2v` + 配对的 `reference_entities` / `reference_entity_names`**；
   - 单次场景/服装/构图参考：直接传本地文件路径给 `reference_images`。
3. **先图后视频（Nano Banana → Omni / Veo I2V）的两段式黄金流水线**：
   - **Wave A（0 积分生图）**：先用 `nano2` / `nano-pro` 按 `16:9` 或 `9:16` 批量出首帧关键图（`count=2~4` 挑最优版），用 `qc_contact_sheet.py` 质检通过；
   - **Wave B（扣积分视频）**：只把过检的首帧送进 `omni-1.2-flash` 或 `veo-lite` 的 `i2v` 模式（可选加 `end_frame` 做首尾帧运镜插值；注意 `omni-1.2-flash` 带 `end_frame` 时最长 10 秒）。
   - **收益**：用免费生图阶段解决 80% 的构图、服装、人脸和光影问题，避免昂贵的视频返工。

---

## 二、Nano Banana 生图提示词技巧（`nano2` / `nano-pro` / `nano2-lite`）

1. **结构化五要素顺序**：`[景别与镜头语言] + [主体特征/动作] + [环境与前景层次] + [光影与色彩氛围] + [材质与画质约束]`。
2. **锁定画幅与干净边界**：显式指定 `--aspect`（如 `16:9`），并在提示词末尾加 `clean edges, no border, no subtitles, no watermark`。
3. **文字排版**：需要画面中出现文字时，用英文双引号精准包裹字样并指明位置与字体风格（如 `bold minimal white sans-serif title "WINTER STUDIO" centered at the top`），开 `count=2~4` 挑错字最少的一张。
4. **模型分工**：
   - 批量探风格/分镜草图：`nano2-lite`（极速）；
   - 正式首帧/多参考一致性（最多 10 图）：`nano2` 或 `nano-pro`。

---

## 三、Omni 1.2 Flash / Veo 3.1 Lite 视频提示词技巧

1. **自然动态与防僵硬口播**：
   - 只描述“保持与参考图一致的面部特征与发型”，不要写“表情与参考图完全一模一样”（会导致脸部僵死）。
   - 写清镜头运动与节奏（如 `slow steady dolly-in`, `gentle handheld breathing`, `subtle wind moving hair and fabric`），避免在 6 秒短片里塞入 4 个大转场。
2. **明确声音预期（防止违和 AI 杂音）**：
   - **纯画面 / 反应镜头**：显式写 `strictly no spoken dialogue, no voiceover; natural ambient room tone / rain / crowd applause only`；
   - **镜头直说口播**：写明 `from 0.0s the subject faces the camera directly and speaks naturally on-camera, relaxed facial muscles, no off-screen narration`。
3. **触发安全过滤（`ContentPolicyError`, exit 5/41）后的改写策略**：
   - 去除受版权保护的角色名、品牌名、名人实名，改为客观视觉特征描述（服装材质、剪裁、配色、年代感）；
   - 去除暴力/武器/医疗/敏感部位词汇，用安全动作词替代；
   - 只把被拦截的条目放进 `retry_manifest.json` 单独复跑，避免波及已成功条目。
4. **视频二次精修与成本控制**：
   - 满意的 720p 视频优先运行 `gflow_upscale_video(scale="1080p")`（实测 0 积分）做高清导出；
   - 需要连续长镜头时，先核验首段成片质量，再用 `gflow_extend_video`（3–10 秒）分段续写，最后用免费工具 `gflow_video_assemble` 拼接配音/字幕。
