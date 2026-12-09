#!/usr/bin/env python3
"""
Standalone pro audio & cinema beat-sync montage workbench for ego-gflow-wave-automation.

Subcommands (zero external vendor lock-in):
  - extract  : Extract clean MP3/WAV audio from a video clip for voiceover QC or remixing
  - mix      : Mix voiceover + BGM with automatic sidechain ducking & EBU R128 loudness normalization
  - beat-cut : Auto-assemble a beat-synced highlight reel MP4 from video clips + BGM + cut_plan
               Supports:
                 * `--xfade` smooth beat-aligned transitions (`fade`/`fadeblack`/`fadewhite`/per-cut)
                 * `--polish` cinema upscale & subtle sharpen/vignette pass
                 * `--voices-json` multi-clip timed voiceover stem + automatic BGM sidechain ducking
                 * `--ass` / `--auto-ass` custom-font ASS subtitle burn-in (`--fonts-dir`)
                 * `--end-card-title` Pillow-rendered dark cinema ending title card
  - separate : Split local stems (vocals/drums/bass/other) via open-source `demucs` (optional)
  - suno     : BYOK Suno-compatible music generation API (reads SUNO_API_BASE_URL & SUNO_API_KEY)
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from audio_beat_analyzer import analyze_audio, write_srt_markers

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
USER_AGENT = "ego-gflow-wave-automation/1.1"


def configure_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def require_tool(name: str, install_hint: str) -> str:
    exe = shutil.which(name)
    if not exe:
        raise SystemExit(f"ERROR: `{name}` not found in PATH.\n  Install: {install_hint}")
    return exe


def probe_duration(path: Path) -> float:
    ffprobe = require_tool("ffprobe", "Windows: winget install Gyan.FFmpeg | macOS: brew install ffmpeg")
    out = subprocess.check_output(
        [
            ffprobe,
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
        encoding="utf-8",
        errors="replace",
    ).strip()
    return float(out)


def fmt_ass_time(sec: float) -> str:
    cs_total = max(0, int(round(sec * 100)))
    h, rem = divmod(cs_total, 360_000)
    m, rem = divmod(rem, 6_000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def load_card_font(font_path: Path | None, size: int):
    from PIL import ImageFont

    candidates: list[Path] = []
    if font_path and font_path.is_file():
        candidates.append(font_path)
    candidates.extend(
        Path(p)
        for p in (
            r"C:\Windows\Fonts\msyhbd.ttc",
            r"C:\Windows\Fonts\simhei.ttf",
            "/System/Library/Fonts/PingFang.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        )
    )
    for cand in candidates:
        if cand.exists():
            try:
                return ImageFont.truetype(str(cand), size)
            except Exception:
                pass
    return ImageFont.load_default()


def render_end_card_png(
    dst: Path,
    width: int,
    height: int,
    title: str,
    subtitle: str | None,
    english_sub: str | None,
    font_path: Path | None,
) -> None:
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        raise SystemExit("ERROR: Pillow is required for --end-card-title. Run: pip install -r requirements.txt")

    img = Image.new("RGB", (width, height), (8, 8, 14))
    draw = ImageDraw.Draw(img)

    cx, cy = width // 2, height // 2
    max_r = int(min(width, height) * 0.48)
    for r in range(max_r, 0, max(4, max_r // 65)):
        alpha = (max_r - r) / max(1.0, float(max_r))
        col = (int(8 + 26 * alpha * alpha), int(8 + 10 * alpha), int(14 + 28 * alpha))
        rx, ry = int(r * (width / max(1, height)) * 0.9), int(r * 0.9)
        draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=col)

    scale = height / 1080.0
    f_title = load_card_font(font_path, max(24, int(round(74 * scale))))
    f_sub = load_card_font(font_path, max(16, int(round(32 * scale))))
    f_small = load_card_font(font_path, max(12, int(round(22 * scale))))

    tw = draw.textlength(title, font=f_title)
    draw.text(((width - tw) / 2, int(cy - 125 * scale)), title, fill=(245, 240, 245), font=f_title)

    bar_half = int(200 * scale)
    bar_y = int(cy - 20 * scale)
    draw.rectangle([cx - bar_half, bar_y, cx + bar_half, bar_y + max(2, int(3 * scale))], fill=(195, 48, 72))

    if subtitle:
        sw = draw.textlength(subtitle, font=f_sub)
        draw.text(((width - sw) / 2, int(cy + 12 * scale)), subtitle, fill=(225, 200, 208), font=f_sub)
    if english_sub:
        ew = draw.textlength(english_sub, font=f_small)
        draw.text(((width - ew) / 2, int(cy + 85 * scale)), english_sub, fill=(135, 130, 150), font=f_small)

    img.save(dst, format="PNG")


def build_auto_ass(
    ass_path: Path,
    width: int,
    height: int,
    font_name: str,
    voice_subtitles: list[tuple[float, float, str, str]],
    captions: list[dict],
    top_tag: str | None,
    footage_end_sec: float,
) -> None:
    scale = height / 1080.0
    dlg_sz = max(24, int(round(52 * scale)))
    spk_sz = max(16, int(round(30 * scale)))
    cap_sz = max(22, int(round(46 * scale)))
    tag_sz = max(14, int(round(28 * scale)))
    m_dlg = max(30, int(round(62 * scale)))
    m_spk = max(60, int(round(124 * scale)))
    m_cap = max(36, int(round(78 * scale)))
    m_tag = max(20, int(round(40 * scale)))

    header = f"""[Script Info]
Title: Beat-Cut Subtitles
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Dialogue,{font_name},{dlg_sz},&H00FFFFFF,&H000000FF,&H000E0810,&H96000000,1,0,0,0,100,100,2,0,1,3.2,1.5,2,80,80,{m_dlg},1
Style: Speaker,{font_name},{spk_sz},&H00D8C8F0,&H000000FF,&H000E0810,&H96000000,1,0,0,0,100,100,4,0,1,2.4,1.2,2,80,80,{m_spk},1
Style: Caption,{font_name},{cap_sz},&H00F8F2F4,&H000000FF,&H000E0810,&H96000000,1,0,0,0,100,100,6,0,1,3.0,1.4,2,80,80,{m_cap},1
Style: TopTag,{font_name},{tag_sz},&H00E8DCE8,&H000000FF,&H000E0810,&H80000000,1,0,0,0,100,100,4,0,1,2.2,1.0,7,48,48,{m_tag},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header.strip()]
    if top_tag:
        lines.append(
            f"Dialogue: 0,{fmt_ass_time(0.4)},{fmt_ass_time(max(1.0, footage_end_sec))},TopTag,,0,0,0,,{{\\fad(600,600)}}{top_tag}"
        )
    for cap in captions:
        t0 = float(cap.get("start", 0.0))
        t1 = float(cap.get("end", t0 + 3.0))
        txt = str(cap.get("text") or "").strip()
        if txt:
            lines.append(
                f"Dialogue: 1,{fmt_ass_time(t0)},{fmt_ass_time(t1)},Caption,,0,0,0,,{{\\fad(450,450)}}{txt}"
            )
    for t0, t1, spk, txt in voice_subtitles:
        if spk:
            lines.append(
                f"Dialogue: 2,{fmt_ass_time(t0)},{fmt_ass_time(t1)},Speaker,,0,0,0,,{{\\fad(180,220)}}— {spk} —"
            )
        lines.append(
            f"Dialogue: 3,{fmt_ass_time(t0)},{fmt_ass_time(t1)},Dialogue,,0,0,0,,{{\\fad(180,220)}}{txt}"
        )

    ass_path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def build_dialogue_stem(
    ffmpeg: str,
    voices_json_path: Path,
    total_dur: float,
    out_wav: Path,
) -> list[tuple[float, float, str, str]]:
    raw_entries = json.loads(voices_json_path.read_text(encoding="utf-8"))
    entries = [raw_entries] if isinstance(raw_entries, dict) else raw_entries
    if not isinstance(entries, list) or not entries:
        raise SystemExit(f"ERROR: --voices-json must be a non-empty JSON array: {voices_json_path}")

    base_dir = voices_json_path.resolve().parent
    v_inputs: list[str] = []
    v_filters: list[str] = []
    v_labels: list[str] = []
    sub_entries: list[tuple[float, float, str, str]] = []

    for idx, item in enumerate(entries):
        raw_file = str(item.get("file") or "").strip()
        if not raw_file:
            raise SystemExit(f"ERROR: Voice entry #{idx + 1} missing `file`.")
        vp = Path(raw_file)
        if not vp.exists():
            vp = base_dir / raw_file
        if not vp.exists():
            raise SystemExit(f"ERROR: Voice audio file not found: {raw_file}")

        start_s = float(item.get("start", 0.0))
        gain_db = float(item.get("gain_db", 2.0))
        vdur = probe_duration(vp)
        delay_ms = max(0, int(round(start_s * 1000)))
        lbl = f"[vc{idx}]"
        v_inputs += ["-i", str(vp)]
        v_filters.append(
            f"[{idx}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"highpass=f=85,volume={gain_db}dB,adelay={delay_ms}|{delay_ms}{lbl}"
        )
        v_labels.append(lbl)

        txt = str(item.get("text") or "").strip()
        if txt:
            spk = str(item.get("speaker") or "").strip()
            end_s = float(item.get("end")) if item.get("end") is not None else min(total_dur - 0.15, start_s + vdur + 0.15)
            sub_entries.append((start_s, max(start_s + 0.5, end_s), spk, txt))

    v_filters.append(
        f"{''.join(v_labels)}amix=inputs={len(v_labels)}:duration=longest:normalize=0,"
        f"apad=whole_dur={total_dur:.3f},atrim=0:{total_dur:.3f},"
        f"loudnorm=I=-15:TP=-1.5:LRA=11[dlg]"
    )
    subprocess.run(
        [
            ffmpeg, "-v", "error", "-y",
            *v_inputs,
            "-filter_complex", ";".join(v_filters),
            "-map", "[dlg]",
            "-c:a", "pcm_s16le",
            str(out_wav),
        ],
        check=True,
    )
    return sub_entries


def cmd_extract(args: argparse.Namespace) -> None:
    ffmpeg = require_tool("ffmpeg", "Windows: winget install Gyan.FFmpeg | macOS: brew install ffmpeg")
    if not args.input.exists():
        raise SystemExit(f"ERROR: Input file not found: {args.input}")
    out_path = args.out or args.input.with_suffix(f".{args.format}")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [ffmpeg, "-v", "error", "-y", "-i", str(args.input), "-vn", "-ar", str(args.sample_rate)]
    if args.mono:
        cmd += ["-ac", "1"]
    if args.format == "mp3":
        cmd += ["-c:a", "libmp3lame", "-q:a", "2"]
    elif args.format == "wav":
        cmd += ["-c:a", "pcm_s16le"]
    cmd.append(str(out_path))
    subprocess.run(cmd, check=True)
    print(f"[EXTRACTED] {out_path} ({out_path.stat().st_size / 1048576:.2f} MB)")


def cmd_mix(args: argparse.Namespace) -> None:
    ffmpeg = require_tool("ffmpeg", "Windows: winget install Gyan.FFmpeg | macOS: brew install ffmpeg")
    for label, p in (("voice", args.voice), ("bgm", args.bgm), ("video", args.video)):
        if p and not p.exists():
            raise SystemExit(f"ERROR: {label} file not found: {p}")
    if not args.voice and not args.bgm:
        raise SystemExit("ERROR: Provide at least --voice or --bgm.")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    target_dur = args.duration
    if target_dur is None:
        if args.video:
            target_dur = probe_duration(args.video)
        elif args.voice:
            target_dur = probe_duration(args.voice)
        else:
            target_dur = probe_duration(args.bgm)

    fade_out_start = max(0.0, target_dur - args.fade_out)
    inputs: list[str] = []
    idx_map: dict[str, int] = {}
    cur_idx = 0

    if args.video:
        inputs += ["-i", str(args.video)]
        idx_map["video"] = cur_idx
        cur_idx += 1
    if args.voice:
        inputs += ["-i", str(args.voice)]
        idx_map["voice"] = cur_idx
        cur_idx += 1
    if args.bgm:
        inputs += ["-stream_loop", "-1", "-i", str(args.bgm)]
        idx_map["bgm"] = cur_idx
        cur_idx += 1

    filters: list[str] = []
    if "voice" in idx_map and "bgm" in idx_map:
        v_i, b_i = idx_map["voice"], idx_map["bgm"]
        filters.append(
            f"[{v_i}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"loudnorm=I={args.lufs}:TP=-1.5:LRA=11,asplit=2[v_main][v_sc]"
        )
        filters.append(
            f"[{b_i}:a]atrim=0:{target_dur:.3f},asetpts=PTS-STARTPTS,"
            f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"volume={args.bgm_volume},afade=t=in:st=0:d={args.fade_in},"
            f"afade=t=out:st={fade_out_start:.3f}:d={args.fade_out}[bgm_pre]"
        )
        filters.append(
            "[bgm_pre][v_sc]sidechaincompress=threshold=0.025:ratio=6:attack=25:release=320[bgm_duck]"
        )
        filters.append(
            f"[v_main][bgm_duck]amix=inputs=2:duration=longest:normalize=0,"
            f"atrim=0:{target_dur:.3f},alimiter=limit=0.95[aout]"
        )
    elif "voice" in idx_map:
        v_i = idx_map["voice"]
        filters.append(
            f"[{v_i}:a]atrim=0:{target_dur:.3f},asetpts=PTS-STARTPTS,"
            f"loudnorm=I={args.lufs}:TP=-1.5:LRA=11[aout]"
        )
    else:
        b_i = idx_map["bgm"]
        filters.append(
            f"[{b_i}:a]atrim=0:{target_dur:.3f},asetpts=PTS-STARTPTS,"
            f"volume={args.bgm_volume},afade=t=in:st=0:d={args.fade_in},"
            f"afade=t=out:st={fade_out_start:.3f}:d={args.fade_out},"
            f"loudnorm=I={args.lufs}:TP=-1.5:LRA=11[aout]"
        )

    cmd = [ffmpeg, "-v", "error", "-y", *inputs, "-filter_complex", ";".join(filters)]
    if "video" in idx_map:
        cmd += ["-map", f"{idx_map['video']}:v:0", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    else:
        cmd += ["-map", "[aout]"]
        if args.out.suffix.lower() == ".wav":
            cmd += ["-c:a", "pcm_s16le"]
        else:
            cmd += ["-c:a", "libmp3lame", "-b:a", "192k"]
    cmd.append(str(args.out))
    subprocess.run(cmd, check=True)
    print(f"[MIXED] {args.out} (dur={target_dur:.2f}s, target={args.lufs} LUFS, size={args.out.stat().st_size / 1048576:.2f} MB)")


def cmd_beat_cut(args: argparse.Namespace) -> None:
    ffmpeg = require_tool("ffmpeg", "Windows: winget install Gyan.FFmpeg | macOS: brew install ffmpeg")
    if not args.bgm.exists():
        raise SystemExit(f"ERROR: BGM audio not found: {args.bgm}")
    if not args.clips_dir.exists():
        raise SystemExit(f"ERROR: Clips directory not found: {args.clips_dir}")
    if args.voices_json and not args.voices_json.exists():
        raise SystemExit(f"ERROR: Voices JSON not found: {args.voices_json}")
    if args.ass and not args.ass.exists():
        raise SystemExit(f"ERROR: ASS subtitle file not found: {args.ass}")
    if args.captions_json and not args.captions_json.exists():
        raise SystemExit(f"ERROR: Captions JSON not found: {args.captions_json}")

    clips = sorted(
        [p for p in args.clips_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS],
        key=lambda p: p.name.lower(),
    )
    if not clips:
        raise SystemExit(f"ERROR: No video files found in {args.clips_dir}")

    if args.analysis_json:
        if not args.analysis_json.exists():
            raise SystemExit(f"ERROR: Analysis JSON not found: {args.analysis_json}")
        analysis = json.loads(args.analysis_json.read_text(encoding="utf-8"))
    else:
        print(f"[ANALYZE] Running automatic beat analysis on {args.bgm.name}...")
        analysis = analyze_audio(
            args.bgm,
            min_clip=args.min_clip,
            max_clip=args.max_clip,
            target_clips=args.max_clips or len(clips),
        )

    cuts = list(analysis.get("cut_plan") or [])
    if args.max_clips:
        cuts = cuts[: args.max_clips]
    if not cuts:
        raise SystemExit("ERROR: Empty `cut_plan` in beat analysis.")

    w, h = (int(x) for x in args.size.lower().split("x"))
    xfade = max(0.0, float(args.xfade))
    crf = "16" if args.polish else "18"
    preset = "medium" if args.polish else "fast"
    args.out.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="beat_cut_") as td:
        tmp_dir = Path(td)
        seg_entries: list[tuple[Path, float, str]] = []

        for idx, cut in enumerate(cuts):
            clip = clips[idx % len(clips)]
            slot_dur = max(0.4, float(cut["duration"]))
            # Add xfade overlap budget to segment length so effective cut timing stays on-beat
            has_next = (idx < len(cuts) - 1) or bool(args.end_card_title)
            seg_dur = slot_dur + (xfade if (xfade > 0 and has_next) else 0.0)
            clip_dur = probe_duration(clip)
            seg_out = tmp_dir / f"seg_{idx:03d}.mp4"

            vf_parts = [
                f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos",
                f"crop={w}:{h}",
            ]
            if args.polish:
                vf_parts += ["unsharp=5:5:0.45:3:3:0.0", "eq=contrast=1.03:saturation=1.05", "vignette=PI/6"]
            vf_parts += [f"fps={args.fps}", "setpts=PTS-STARTPTS", "format=yuv420p"]
            vf = ",".join(vf_parts)

            cmd = [ffmpeg, "-v", "error", "-y"]
            if clip_dur < seg_dur + 0.1:
                cmd += ["-stream_loop", "-1"]
            cmd += [
                "-i", str(clip),
                "-t", f"{seg_dur:.3f}",
                "-vf", vf,
                "-an",
                "-c:v", "libx264",
                "-preset", preset,
                "-crf", crf,
                "-video_track_timescale", "30000",
                str(seg_out),
            ]
            subprocess.run(cmd, check=True)
            trans = str(cut.get("transition") or args.transition)
            seg_entries.append((seg_out, seg_dur, trans))
            print(f"  [SLOT {idx + 1:02d}/{len(cuts):02d}] {clip.name} -> {slot_dur:.2f}s ({cut.get('end_marker', 'beat')})")

        footage_end_sec = sum(float(c["duration"]) for c in cuts)

        # Optional Pillow-rendered ending title card
        if args.end_card_title:
            end_png = tmp_dir / "end_card.png"
            render_end_card_png(
                end_png,
                w,
                h,
                args.end_card_title,
                args.end_card_sub,
                args.end_card_eng,
                args.end_card_font,
            )
            end_dur = max(1.5, float(args.end_card_dur))
            end_mp4 = tmp_dir / "seg_endcard.mp4"
            subprocess.run(
                [
                    ffmpeg, "-v", "error", "-y",
                    "-loop", "1", "-i", str(end_png),
                    "-t", f"{end_dur:.3f}",
                    "-vf", f"fps={args.fps},fade=t=out:st={max(0.0, end_dur - 1.2):.3f}:d=1.2,format=yuv420p",
                    "-an",
                    "-c:v", "libx264", "-preset", preset, "-crf", crf,
                    "-video_track_timescale", "30000",
                    str(end_mp4),
                ],
                check=True,
            )
            if seg_entries:
                p_last, d_last, _ = seg_entries[-1]
                seg_entries[-1] = (p_last, d_last, "fadeblack")
            seg_entries.append((end_mp4, end_dur, "none"))
            print(f"  [END CARD] {args.end_card_title!r} -> {end_dur:.2f}s")

        # Stitch video track (xfade graph if xfade > 0 and > 1 segment, else fast concat)
        stitched_vid = tmp_dir / "stitched_video.mp4"
        if xfade > 0.0 and len(seg_entries) > 1:
            v_inputs: list[str] = []
            for p, _, _ in seg_entries:
                v_inputs += ["-i", str(p)]
            fc_parts: list[str] = []
            cur_lbl = "[0:v]"
            offset = seg_entries[0][1] - xfade
            for i in range(1, len(seg_entries)):
                trans = seg_entries[i - 1][2]
                out_lbl = f"[v{i}]" if i < len(seg_entries) - 1 else "[vout]"
                fc_parts.append(
                    f"{cur_lbl}[{i}:v]xfade=transition={trans}:duration={xfade:.3f}:offset={max(0.0, offset):.3f}{out_lbl}"
                )
                cur_lbl = out_lbl
                if i < len(seg_entries) - 1:
                    offset += seg_entries[i][1] - xfade
            total_dur = offset + seg_entries[-1][1]
            fc_parts.append("[vout]fade=t=in:st=0:d=0.45,format=yuv420p[vfin]")
            subprocess.run(
                [
                    ffmpeg, "-v", "error", "-y",
                    *v_inputs,
                    "-filter_complex", ";".join(fc_parts),
                    "-map", "[vfin]",
                    "-c:v", "libx264", "-preset", preset, "-crf", crf,
                    str(stitched_vid),
                ],
                check=True,
            )
        else:
            concat_txt = tmp_dir / "concat.txt"
            concat_txt.write_text(
                "\n".join(f"file '{p.as_posix()}'" for p, _, _ in seg_entries) + "\n",
                encoding="utf-8",
            )
            total_dur = sum(d for _, d, _ in seg_entries)
            subprocess.run(
                [
                    ffmpeg, "-v", "error", "-y",
                    "-f", "concat", "-safe", "0", "-i", str(concat_txt),
                    "-c:v", "copy",
                    str(stitched_vid),
                ],
                check=True,
            )

        # Build master audio (BGM only OR timed multi-voice stem + automatic BGM sidechain ducking)
        master_audio = tmp_dir / "master_audio.wav"
        fade_start = max(0.0, total_dur - args.fade_out)
        voice_subs: list[tuple[float, float, str, str]] = []

        if args.voices_json:
            dlg_wav = tmp_dir / "dialogue_stem.wav"
            voice_subs = build_dialogue_stem(ffmpeg, args.voices_json, total_dur, dlg_wav)
            bgm_vol = args.bgm_volume if args.bgm_volume is not None else 0.82
            mix_fc = (
                "[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,asplit=2[v_main][v_sc];"
                f"[1:a]atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,"
                "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                f"volume={bgm_vol},afade=t=in:st=0:d={args.fade_in},"
                f"afade=t=out:st={fade_start:.3f}:d={args.fade_out}[bgm_pre];"
                "[bgm_pre][v_sc]sidechaincompress=threshold=0.018:ratio=5.5:attack=20:release=360:makeup=1[bgm_duck];"
                f"[v_main][bgm_duck]amix=inputs=2:duration=first:normalize=0,"
                f"loudnorm=I={args.lufs}:TP=-1.2:LRA=11,alimiter=limit=0.96[aout]"
            )
            subprocess.run(
                [
                    ffmpeg, "-v", "error", "-y",
                    "-i", str(dlg_wav),
                    "-stream_loop", "-1", "-i", str(args.bgm),
                    "-filter_complex", mix_fc,
                    "-map", "[aout]",
                    "-c:a", "pcm_s16le",
                    str(master_audio),
                ],
                check=True,
            )
        else:
            bgm_vol = args.bgm_volume if args.bgm_volume is not None else 1.0
            af = (
                f"[0:a]atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,"
                f"volume={bgm_vol},afade=t=in:st=0:d={args.fade_in},"
                f"afade=t=out:st={fade_start:.3f}:d={args.fade_out},"
                f"loudnorm=I={args.lufs}:TP=-1.5:LRA=11[aout]"
            )
            subprocess.run(
                [
                    ffmpeg, "-v", "error", "-y",
                    "-stream_loop", "-1", "-i", str(args.bgm),
                    "-filter_complex", af,
                    "-map", "[aout]",
                    "-c:a", "pcm_s16le",
                    str(master_audio),
                ],
                check=True,
            )

        # Optional ASS subtitle burn-in (external --ass OR generated --auto-ass)
        ass_to_burn: Path | None = None
        if args.ass:
            ass_to_burn = tmp_dir / "subs.ass"
            shutil.copy2(args.ass, ass_to_burn)
        elif args.auto_ass:
            raw_caps = json.loads(args.captions_json.read_text(encoding="utf-8")) if args.captions_json else []
            captions = [raw_caps] if isinstance(raw_caps, dict) else list(raw_caps)
            ass_to_burn = tmp_dir / "subs.ass"
            build_auto_ass(
                ass_to_burn,
                w,
                h,
                args.font_name,
                voice_subs,
                captions,
                args.top_tag,
                footage_end_sec,
            )
            if args.out_ass:
                args.out_ass.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ass_to_burn, args.out_ass)
                print(f"  [SAVED ASS] {args.out_ass}")

        # Final mux (with optional libass subtitle burn-in)
        mux_cmd = [ffmpeg, "-v", "error", "-y", "-i", str(stitched_vid), "-i", str(master_audio)]
        if ass_to_burn:
            ass_esc = ass_to_burn.as_posix().replace(":", "\\:")
            if args.fonts_dir and args.fonts_dir.exists():
                fonts_tmp = tmp_dir / "fonts"
                fonts_tmp.mkdir()
                for fp in args.fonts_dir.glob("*"):
                    if fp.is_file() and fp.suffix.lower() in {".ttf", ".otf", ".ttc"}:
                        shutil.copy2(fp, fonts_tmp / fp.name)
                fdir_esc = fonts_tmp.as_posix().replace(":", "\\:")
                sub_vf = f"ass='{ass_esc}':fontsdir='{fdir_esc}'"
            else:
                sub_vf = f"ass='{ass_esc}'"
            mux_cmd += [
                "-vf", sub_vf,
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "libx264", "-preset", preset, "-crf", crf, "-pix_fmt", "yuv420p",
            ]
        else:
            mux_cmd += ["-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy"]

        mux_cmd += ["-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", "-shortest", str(args.out)]
        subprocess.run(mux_cmd, check=True)

    print(
        f"[BEAT-CUT DONE] {args.out} ({w}x{h}@{args.fps}fps, {len(cuts)} beat cuts, "
        f"xfade={xfade}s, voices={len(voice_subs)}, dur={total_dur:.2f}s, "
        f"{args.out.stat().st_size / 1048576:.2f} MB)"
    )


def cmd_separate(args: argparse.Namespace) -> None:
    demucs = require_tool("demucs", "pip install demucs")
    if not args.input.exists():
        raise SystemExit(f"ERROR: Input audio not found: {args.input}")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [demucs, "-n", args.model, "-o", str(args.out_dir)]
    if args.two_stems:
        cmd += ["--two-stems", args.two_stems]
    cmd.append(str(args.input))
    print(f"[SEPARATE] Running: {' '.join(cmd)}")
    subprocess.run(cmd, check=True)
    print(f"[SEPARATED] Stems saved under: {args.out_dir}")


def cmd_suno(args: argparse.Namespace) -> None:
    try:
        import requests
    except ImportError:
        raise SystemExit("ERROR: `requests` is required for Suno API mode. Run: pip install -r requirements.txt")

    base_url = (args.base_url or os.environ.get("SUNO_API_BASE_URL") or "").strip().rstrip("/")
    if not base_url:
        raise SystemExit(
            "ERROR: Provide --base-url or set SUNO_API_BASE_URL (e.g. your Suno-compatible API endpoint)."
        )
    api_key = (os.environ.get("SUNO_API_KEY") or "").strip()
    if not api_key and args.prompt_key:
        api_key = getpass.getpass("Enter SUNO_API_KEY: ").strip()
    if not api_key:
        raise SystemExit("ERROR: Set SUNO_API_KEY env var or pass --prompt-key (never hardcode keys).")

    prompt = args.prompt_file.read_text(encoding="utf-8").strip() if args.prompt_file else (args.prompt or "").strip()
    if not prompt:
        raise SystemExit("ERROR: Provide --prompt or --prompt-file.")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    payload: dict = {
        "model": "suno",
        "version": args.version,
        "custom": not args.simple,
        "instrumental": args.instrumental,
        "prompt": prompt,
    }
    if not args.simple:
        if args.title:
            payload["title"] = args.title
        if args.style:
            payload["style"] = args.style
    if args.vocal_gender:
        payload["vocal_gender"] = args.vocal_gender

    resp = requests.post(f"{base_url}/v1/music/generations", headers=headers, json=payload, timeout=30)
    resp.raise_for_status()
    body = resp.json()
    items = body.get("data")
    task_id = str(items[0]["task_id"]) if isinstance(items, list) and items and items[0].get("task_id") else None
    if not task_id:
        raise SystemExit(f"ERROR: Unexpected Suno submit response: {body}")
    print(f"[SUNO SUBMIT] task_id={task_id} version={args.version}", flush=True)

    t0 = time.time()
    task_data = None
    while time.time() - t0 < args.timeout:
        pr = requests.get(
            f"{base_url}/v1/music/tasks/{task_id}",
            headers={"Authorization": f"Bearer {api_key}", "User-Agent": USER_AGENT},
            timeout=30,
        )
        pr.raise_for_status()
        d = pr.json().get("data") or {}
        st = str(d.get("status") or "").lower()
        print(f"[SUNO POLL] {task_id}: status={st} elapsed={time.time() - t0:.0f}s", flush=True)
        if st == "completed":
            task_data = d
            break
        if st in ("failed", "error", "cancelled"):
            raise SystemExit(f"ERROR: Suno task {task_id} failed: {d}")
        time.sleep(5)
    if task_data is None:
        raise SystemExit(f"ERROR: Suno task {task_id} timed out after {args.timeout}s")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    tracks = (task_data.get("result") or {}).get("music") or []
    saved: list[dict] = []
    for i, tr in enumerate(tracks, start=1):
        url = (tr.get("audio_url") or "").strip()
        if not url:
            continue
        dst = args.out_dir / f"{args.prefix}_track{i}.mp3"
        dl = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=120)
        dl.raise_for_status()
        dst.write_bytes(dl.content)
        rec = {"index": i, "file": str(dst.resolve()), "title": tr.get("title"), "duration": tr.get("duration")}
        print(f"[SAVED] {dst} ({dst.stat().st_size / 1048576:.2f} MB)")
        if args.analyze:
            ana = analyze_audio(dst)
            ana_path = dst.with_name(f"{dst.stem}_beat_analysis.json")
            ana_path.write_text(json.dumps(ana, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            write_srt_markers(ana, dst.with_name(f"{dst.stem}_markers.srt"))
            rec["bpm"] = ana["bpm"]
            rec["drop_time"] = ana["drop_time"]
            rec["analysis_json"] = str(ana_path.resolve())
            print(f"[ANALYZED] {dst.name}: BPM={ana['bpm']} drop={ana['drop_time']}s cuts={len(ana['cut_plan'])}")
        saved.append(rec)

    manifest_path = args.out_dir / f"{args.prefix}_manifest.json"
    manifest_path.write_text(
        json.dumps({"task_id": task_id, "version": args.version, "tracks": saved}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[DONE] Manifest: {manifest_path}")


def main() -> None:
    configure_stdout()
    parser = argparse.ArgumentParser(description="Standalone pro audio & cinema beat-sync montage workbench")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ext = sub.add_parser("extract", help="Extract clean audio track from video for QC or remixing")
    p_ext.add_argument("input", type=Path)
    p_ext.add_argument("--out", type=Path, default=None)
    p_ext.add_argument("--format", choices=["mp3", "wav"], default="mp3")
    p_ext.add_argument("--sample-rate", type=int, default=48000)
    p_ext.add_argument("--mono", action="store_true")
    p_ext.set_defaults(func=cmd_extract)

    p_mix = sub.add_parser("mix", help="Mix voiceover + BGM with auto sidechain ducking & EBU R128 loudness")
    p_mix.add_argument("--voice", type=Path, default=None, help="Narration / dialogue audio path")
    p_mix.add_argument("--bgm", type=Path, default=None, help="Background music audio path")
    p_mix.add_argument("--video", type=Path, default=None, help="Optional video file to mux the mixed audio onto")
    p_mix.add_argument("--out", type=Path, required=True, help="Output MP4/MP3/WAV path")
    p_mix.add_argument("--bgm-volume", type=float, default=0.35, help="Base BGM volume before ducking (default: 0.35)")
    p_mix.add_argument("--lufs", type=float, default=-14.0, help="Target EBU R128 loudness in LUFS (default: -14)")
    p_mix.add_argument("--fade-in", type=float, default=0.6)
    p_mix.add_argument("--fade-out", type=float, default=1.5)
    p_mix.add_argument("--duration", type=float, default=None)
    p_mix.set_defaults(func=cmd_mix)

    p_cut = sub.add_parser("beat-cut", help="Auto-assemble beat-synced highlight reel MP4 from video clips + BGM")
    p_cut.add_argument("clips_dir", type=Path, help="Folder of generated MP4/MOV clips")
    p_cut.add_argument("--bgm", type=Path, required=True, help="BGM audio track")
    p_cut.add_argument("--out", type=Path, required=True, help="Output beat-synced MP4 path")
    p_cut.add_argument("--analysis-json", type=Path, default=None, help="Optional precomputed audio_beat_analyzer JSON")
    p_cut.add_argument("--size", default="1920x1080", help="Output WxH (e.g. 1920x1080 or 1080x1920)")
    p_cut.add_argument("--fps", type=int, default=30)
    p_cut.add_argument("--min-clip", type=float, default=2.0)
    p_cut.add_argument("--max-clip", type=float, default=5.0)
    p_cut.add_argument("--max-clips", type=int, default=None)
    p_cut.add_argument("--xfade", type=float, default=0.0, help="Smooth xfade transition duration in seconds (e.g. 0.35; 0 = hard cut)")
    p_cut.add_argument("--transition", default="fade", help="Default xfade transition (fade, fadeblack, fadewhite, dissolve, wipeleft)")
    p_cut.add_argument("--polish", action="store_true", help="Apply cinema Lanczos upscale, subtle unsharp, contrast, vignette & CRF 16")
    p_cut.add_argument("--voices-json", type=Path, default=None, help="JSON array of timed dialogue clips for auto sidechain-ducking mix")
    p_cut.add_argument("--bgm-volume", type=float, default=None, help="Base BGM volume (default: 0.82 with voices, 1.0 without)")
    p_cut.add_argument("--lufs", type=float, default=-14.0, help="Target master loudness in LUFS (default: -14)")
    p_cut.add_argument("--ass", type=Path, default=None, help="External .ass subtitle file to burn in")
    p_cut.add_argument("--auto-ass", action="store_true", help="Auto-generate & burn lower-third .ass subtitles from --voices-json / --captions-json")
    p_cut.add_argument("--out-ass", type=Path, default=None, help="Optional path to save the auto-generated .ass file")
    p_cut.add_argument("--captions-json", type=Path, default=None, help="Optional JSON array of {start, end, text} poetic captions for --auto-ass")
    p_cut.add_argument("--top-tag", default=None, help="Optional subtle top-left tag for --auto-ass (e.g. 'ACT 01 | 周目一')")
    p_cut.add_argument("--fonts-dir", type=Path, default=None, help="Folder of custom .ttf/.otf fonts for ASS subtitle rendering")
    p_cut.add_argument("--font-name", default="Source Han Serif SC", help="Font family name for --auto-ass (default: Source Han Serif SC)")
    p_cut.add_argument("--end-card-title", default=None, help="Optional cinema ending title card main text")
    p_cut.add_argument("--end-card-sub", default=None, help="Optional ending title card subtitle")
    p_cut.add_argument("--end-card-eng", default=None, help="Optional ending title card small English tagline")
    p_cut.add_argument("--end-card-dur", type=float, default=4.5, help="Ending title card duration in seconds (default: 4.5)")
    p_cut.add_argument("--end-card-font", type=Path, default=None, help="Custom .ttf/.otf font file for ending title card")
    p_cut.add_argument("--fade-in", type=float, default=0.5)
    p_cut.add_argument("--fade-out", type=float, default=2.0)
    p_cut.set_defaults(func=cmd_beat_cut)

    p_sep = sub.add_parser("separate", help="Local open-source stem separation via demucs (optional)")
    p_sep.add_argument("input", type=Path)
    p_sep.add_argument("--out-dir", type=Path, default=Path("./stems"))
    p_sep.add_argument("--model", default="htdemucs", help="Demucs model name (default: htdemucs)")
    p_sep.add_argument("--two-stems", default=None, help="e.g. 'vocals' to split vocals vs accompaniment")
    p_sep.set_defaults(func=cmd_separate)

    p_suno = sub.add_parser("suno", help="BYOK Suno-compatible music generation + optional beat analysis")
    p_suno.add_argument("--title", required=True)
    p_suno.add_argument("--style", default="")
    p_suno.add_argument("--prompt", default=None)
    p_suno.add_argument("--prompt-file", type=Path, default=None)
    p_suno.add_argument("--prefix", default="bgm_suno")
    p_suno.add_argument("--version", default="v6")
    p_suno.add_argument("--instrumental", action="store_true")
    p_suno.add_argument("--vocal-gender", default=None)
    p_suno.add_argument("--simple", action="store_true")
    p_suno.add_argument("--base-url", default=None, help="Suno-compatible API base URL (or env SUNO_API_BASE_URL)")
    p_suno.add_argument("--prompt-key", action="store_true", help="Prompt interactively for SUNO_API_KEY")
    p_suno.add_argument("--out-dir", type=Path, default=Path("./music"))
    p_suno.add_argument("--timeout", type=int, default=360)
    p_suno.add_argument("--analyze", action="store_true", help="Automatically run beat/BPM/Drop analysis on downloaded MP3s")
    p_suno.set_defaults(func=cmd_suno)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
