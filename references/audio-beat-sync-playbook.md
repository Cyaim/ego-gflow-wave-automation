# 独立专业音频与配乐卡点链路手册

本手册覆盖 **零外部平台绑定** 的本地专业音频与配乐卡点全链路：从任意本地音频/视频或 BYOK Suno 配乐出发，自动算 **BPM / Drop / 节拍点 / 剪辑表**，再到 **自动闪避混音（Sidechain Ducking + `-14 LUFS`）** 与 **一键按节拍混剪成片**。

---

## 一、五步音画卡点闭环

```mermaid
flowchart LR
    A["1. 获取配乐/人声<br/>本地 MP3/WAV · gflow_narrate · BYOK Suno"] --> B["2. 节拍与 Drop 分析<br/>audio_beat_analyzer.py"]
    B --> C["输出 beat_analysis.json<br/>+ cut_plan + 剪映/PR .srt 标记"]
    C --> D["3. 自动卡点剪辑成片<br/>audio_workbench.py beat-cut"]
    D --> E["4. 人声闪避混音 + -14 LUFS<br/>audio_workbench.py mix"]
    E --> F["5. 抽音听检 + Contact Sheet 验收<br/>audio_workbench.py extract & qc_contact_sheet.py"]
```

---

## 二、核心命令速查

### 1. 任意音频 / 视频节拍、BPM 与 Drop 分析（完全离线，0 费用）

```powershell
python "<SKILL_DIR>/scripts/audio_beat_analyzer.py" ./bgm.mp3 --min-clip 2.0 --max-clip 4.5 --srt-markers ./bgm_markers.srt
```

输出 `<stem>_beat_analysis.json` 包含：
- `bpm`（自动做八度归位到自然 `75–165 BPM` 区间，避免半拍/倍拍误判）
- `drop_time`（前奏/铺垫段内最大持续 RMS 能量跃升时刻）与 `climax_peaks`（全曲 Top-5 高能段）
- `beat_times` / `strong_beats`（基于局部自适应阈值 Spectral Flux 的精准重拍列表）
- `cut_plan`：每段自动对齐 Drop 或最强节拍的切片起止时间，可直接交给 `beat-cut` 消费；同步导出的 `.srt` 标记轨可直接拖进**剪映 / Premiere / DaVinci Resolve** 对拍精修。

### 2. 一键按节拍自动混剪视频成片（`beat-cut`，支持剧场级转场/多段原声/字幕/片尾卡）

基础版（硬切卡点 + BGM `-14 LUFS`）：
```powershell
python "<SKILL_DIR>/scripts/audio_workbench.py" beat-cut ./final_clips --bgm ./bgm.mp3 --out ./deliverables/highlight_1080p.mp4 --size 1920x1080 --fps 30
```

剧场版 PV 全功能一键出片（`--xfade` 平滑转场 + `--polish` 电影调色锐化 + `--voices-json` 多句定时原声自动闪避混音 + `--auto-ass` 自定义字体下三分之一字幕烧录 + `--end-card-title` 片尾落版卡）：
```powershell
python "<SKILL_DIR>/scripts/audio_workbench.py" beat-cut ./final_clips \
  --bgm ./bgm.mp3 \
  --analysis-json ./bgm_beat_analysis.json \
  --out ./deliverables/act01_pv_1080p.mp4 \
  --size 1920x1080 --fps 30 --xfade 0.35 --transition fade --polish \
  --voices-json ./examples/voices_timeline.example.json \
  --auto-ass --out-ass ./deliverables/act01_pv.ass \
  --fonts-dir ./fonts --font-name "Source Han Serif SC" \
  --top-tag "第一幕 · 周目一 | ACT 01" \
  --end-card-title "魔法少女的魔女审判" \
  --end-card-sub "第一幕 · 周目一 终" \
  --end-card-eng "ACT 01 FINALE" \
  --end-card-dur 5.0
```

- 在 `analysis_json` 的 `cut_plan[]` 中可为单段指定 `"transition": "fadeblack"` / `"fadewhite"` 覆盖全局 `--transition`；
- 若已手修 `.ass` 文件，可改传 `--ass ./custom.ass --fonts-dir ./fonts` 直接烧录；
- 竖屏短视频（抖音 / Reels / Shorts）将 `--size` 改为 `1080x1920`。

### 3. 口播 + BGM 自动闪避混音与响度标准化（`mix`）

配合 `gflow_narrate`（或外部配音），自动在人声开口时用 `sidechaincompress` 压低 BGM、人声停顿后平滑回升，并统一输出流媒体标准 `-14 LUFS`：

```powershell
python "<SKILL_DIR>/scripts/audio_workbench.py" mix --video ./deliverables/highlight_1080p.mp4 --voice ./narration.mp3 --bgm ./bgm.mp3 --bgm-volume 0.35 --lufs -14 --out ./deliverables/final_mixed.mp4
```

### 4. 口播发音听检抽音轨（`extract`）

在给带中文/英文口播的视频做高清导出前，先抽音轨检查发音与吞字：

```powershell
python "<SKILL_DIR>/scripts/audio_workbench.py" extract ./outputs/VID01.mp4 --format mp3 --out ./qc/VID01.mp3
```

### 5. 本地开源音频分轨（`separate`，可选）

如需把混合音频拆出人声 / 鼓 / 贝斯 / 伴奏（替代付费云端分轨）：

```powershell
pip install demucs
python "<SKILL_DIR>/scripts/audio_workbench.py" separate ./song.mp3 --two-stems vocals --out-dir ./stems
```

### 6. BYOK Suno 兼容定制配乐生成（`suno`，完全中立无供应商绑定）

不硬编码任何第三方推广域名或密钥，通过环境变量自行指定你使用的 Suno 兼容 API 端点与 Key，并加 `--analyze` 在下载双轨 MP3 后自动完成 BPM / Drop / 剪辑表分析：

```powershell
$env:SUNO_API_BASE_URL = "https://your-suno-compatible-api.example.com"
$env:SUNO_API_KEY = "YOUR_SUNO_API_KEY"

python "<SKILL_DIR>/scripts/audio_workbench.py" suno \
  --title "Cyberpunk Trailer BGM" \
  --style "cinematic hybrid electronic, taiko drums, deep bass drop, 130 bpm, instrumental" \
  --prompt "[Intro] Subtle atmospheric pulse\n[Drop] Massive rhythmic synth and drums\n[Outro] Clean orchestral resolve" \
  --version v6 --instrumental --out-dir ./music --analyze
```
