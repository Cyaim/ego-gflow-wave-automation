#!/usr/bin/env python3
"""
Standalone pro audio & beat-sync montage workbench for ego-gflow-wave-automation.

Subcommands (zero external vendor lock-in):
  - extract  : Extract clean MP3/WAV audio from a video clip for voiceover QC or remixing
  - mix      : Mix voiceover + BGM with automatic sidechain ducking & EBU R128 loudness normalization
  - beat-cut : Auto-assemble a beat-synced highlight reel MP4 from video clips + BGM + cut_plan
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
USER_AGENT = "ego-gflow-wave-automation/1.0"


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
            f"[bgm_pre][v_sc]sidechaincompress=threshold=0.025:ratio=6:attack=25:release=320[bgm_duck]"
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
    args.out.parent.mkdir(parents=True, exist_ok=True)
    total_dur = sum(float(c["duration"]) for c in cuts)

    with tempfile.TemporaryDirectory(prefix="beat_cut_") as td:
        tmp_dir = Path(td)
        seg_paths: list[Path] = []
        for idx, cut in enumerate(cuts):
            clip = clips[idx % len(clips)]
            slot_dur = max(0.3, float(cut["duration"]))
            clip_dur = probe_duration(clip)
            seg_out = tmp_dir / f"seg_{idx:03d}.mp4"
            # Loop short clips if slot_dur > clip_dur; scale & center-crop to exact WxH
            vf = (
                f"scale={w}:{h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{h},fps={args.fps},setpts=PTS-STARTPTS,format=yuv420p"
            )
            cmd = [ffmpeg, "-v", "error", "-y"]
            if clip_dur < slot_dur + 0.1:
                cmd += ["-stream_loop", "-1"]
            cmd += [
                "-i", str(clip),
                "-t", f"{slot_dur:.3f}",
                "-vf", vf,
                "-an",
                "-c:v", "libx264",
                "-preset", "fast",
                "-crf", "18",
                "-video_track_timescale", "30000",
                str(seg_out),
            ]
            subprocess.run(cmd, check=True)
            seg_paths.append(seg_out)
            print(f"  [SLOT {idx + 1:02d}/{len(cuts):02d}] {clip.name} -> {slot_dur:.2f}s ({cut.get('end_marker', 'beat')})")

        concat_txt = tmp_dir / "concat.txt"
        concat_txt.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in seg_paths) + "\n",
            encoding="utf-8",
        )

        fade_start = max(0.0, total_dur - args.fade_out)
        af = (
            f"[1:a]atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d={args.fade_in},afade=t=out:st={fade_start:.3f}:d={args.fade_out},"
            f"loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
        )
        mux_cmd = [
            ffmpeg, "-v", "error", "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-stream_loop", "-1", "-i", str(args.bgm),
            "-filter_complex", af,
            "-map", "0:v:0", "-map", "[aout]",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest",
            str(args.out),
        ]
        subprocess.run(mux_cmd, check=True)

    print(
        f"[BEAT-CUT DONE] {args.out} ({w}x{h}@{args.fps}fps, {len(cuts)} beat cuts, "
        f"dur={total_dur:.2f}s, {args.out.stat().st_size / 1048576:.2f} MB)"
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
        pr = requests.get(f"{base_url}/v1/music/tasks/{task_id}", headers={"Authorization": f"Bearer {api_key}", "User-Agent": USER_AGENT}, timeout=30)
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
    parser = argparse.ArgumentParser(description="Standalone pro audio & beat-sync montage workbench")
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
    p_cut.add_argument("--fade-in", type=float, default=0.4)
    p_cut.add_argument("--fade-out", type=float, default=1.2)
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
