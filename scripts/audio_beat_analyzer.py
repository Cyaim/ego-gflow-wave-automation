#!/usr/bin/env python3
"""
Local FFmpeg + NumPy audio beat, BPM, Drop, and beat-synced cut-plan analyzer.

Works completely offline on any audio (MP3/WAV/M4A/FLAC/OGG) or video (MP4/MOV) file:
  1. Decodes mono 22.05 kHz PCM via FFmpeg
  2. Computes Hann-windowed STFT spectral flux with adaptive local-mean thresholding
  3. Detects onset beats, octave-normalized BPM, strongest Drop point, and climax peaks
  4. Generates a beat-snapped `cut_plan` array for automatic video montage editing
  5. Optionally writes an `.srt` beat/drop marker track for CapCut / Premiere / DaVinci
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import numpy as np
except ImportError:
    raise SystemExit("ERROR: `numpy` is required. Install dependencies with:\n  pip install -r requirements.txt")


def configure_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def require_ffmpeg() -> None:
    if not shutil.which("ffmpeg"):
        raise SystemExit(
            "ERROR: `ffmpeg` not found in PATH.\n"
            "  Windows: winget install Gyan.FFmpeg\n"
            "  macOS:   brew install ffmpeg"
        )


def format_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_cut_plan(
    duration: float,
    beats: list[dict],
    drop_time: float | None,
    min_clip: float,
    max_clip: float,
    target_clips: int | None = None,
) -> list[dict]:
    """Build beat-snapped clip cut segments covering [0, duration]."""
    if duration <= 0:
        return []
    if target_clips and target_clips >= 1:
        ideal = duration / target_clips
        min_clip = max(0.8, ideal * 0.65)
        max_clip = max(min_clip + 0.5, ideal * 1.35)

    cuts: list[dict] = []
    cur = 0.0
    idx = 1

    while cur < duration - 0.25:
        remaining = duration - cur
        if remaining <= max_clip * 1.15:
            end_t = duration
            marker = "outro"
        else:
            lo = cur + min_clip
            hi = min(duration - 0.3, cur + max_clip)
            # Prefer drop point if it falls cleanly inside [lo, hi]
            if drop_time is not None and lo <= drop_time <= hi:
                end_t = drop_time
                marker = "drop"
            else:
                candidates = [b for b in beats if lo <= b["time"] <= hi]
                if candidates:
                    best = max(candidates, key=lambda b: b["strength"])
                    end_t = best["time"]
                    marker = "strong_beat" if best["strength"] >= 2.0 else "beat"
                else:
                    end_t = min(duration, cur + (min_clip + max_clip) / 2.0)
                    marker = "grid"

        cuts.append(
            {
                "clip_index": idx,
                "start": round(cur, 3),
                "end": round(end_t, 3),
                "duration": round(end_t - cur, 3),
                "end_marker": marker,
            }
        )
        cur = end_t
        idx += 1
        if target_clips and len(cuts) >= target_clips:
            cuts[-1]["end"] = round(duration, 3)
            cuts[-1]["duration"] = round(duration - cuts[-1]["start"], 3)
            cuts[-1]["end_marker"] = "outro"
            break

    return cuts


def analyze_audio(
    media_path: Path,
    energy_step: float = 2.0,
    min_clip: float = 2.0,
    max_clip: float = 5.0,
    target_clips: int | None = None,
    sensitivity: float = 1.15,
) -> dict:
    """Decode audio via FFmpeg and compute BPM, beats, Drop, energy timeline, and cut plan."""
    require_ffmpeg()
    sr = 22050
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-v", "error",
            "-i", str(media_path),
            "-vn",
            "-ac", "1",
            "-ar", str(sr),
            "-f", "f32le",
            "-",
        ]
    )
    y = np.frombuffer(raw, dtype=np.float32)
    if y.size < 2048:
        raise RuntimeError(f"Audio stream too short or missing in: {media_path}")

    duration = float(len(y) / sr)
    hop = sr // 100  # 10 ms frame step (100 Hz envelope)
    win = 1024
    n_frames = max(1, (len(y) - win) // hop)
    hann = np.hanning(win).astype(np.float32)

    # Vectorized framing for speed
    indices = (np.arange(n_frames)[:, None] * hop) + np.arange(win)[None, :]
    frames = y[indices] * hann[None, :]
    rms_100 = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    mags = np.abs(np.fft.rfft(frames, axis=1))

    # Half-wave rectified spectral flux
    diff_mags = np.diff(mags, axis=0, prepend=mags[:1])
    flux = np.sum(np.maximum(0.0, diff_mags), axis=1)

    # Adaptive local threshold (sliding 1.0s window = 100 frames)
    kernel = np.ones(101, dtype=np.float32) / 101.0
    local_mean = np.convolve(flux, kernel, mode="same")
    flux_std = float(np.std(flux) + 1e-6)
    flux_norm = (flux - local_mean) / flux_std

    # Peak picking with minimum 260ms separation (up to ~230 BPM)
    min_dist = 26
    beats: list[dict] = []
    last_p = -min_dist
    for i in range(2, len(flux_norm) - 2):
        val = float(flux_norm[i])
        if (
            i - last_p >= min_dist
            and val >= sensitivity
            and val >= flux_norm[i - 1]
            and val >= flux_norm[i + 1]
        ):
            beats.append({"time": round(float(i * hop / sr), 3), "strength": round(val, 2)})
            last_p = i

    beat_times = [b["time"] for b in beats]

    # Estimate BPM via median inter-beat interval, normalized to [75, 165] BPM
    if len(beat_times) >= 4:
        diffs = np.diff(beat_times)
        valid = diffs[(diffs >= 0.25) & (diffs <= 1.2)]
        med_ibi = float(np.median(valid)) if len(valid) else 0.5
        bpm = 60.0 / med_ibi
        while bpm < 75.0:
            bpm *= 2.0
        while bpm > 165.0:
            bpm /= 2.0
        bpm = round(bpm, 1)
    else:
        bpm = 120.0

    # Detect main Drop: biggest sustained RMS jump (1.5s after vs 1.5s before) in first 45% of track
    w15 = 150
    search_end = min(len(rms_100) - w15, int(max(25.0, duration * 0.45) * 100))
    drop_time: float | None = None
    max_jump = 0.0
    for idx in range(w15, max(w15 + 1, search_end)):
        t_sec = idx / 100.0
        if t_sec < 2.5:
            continue
        before = float(np.mean(rms_100[idx - w15 : idx]))
        after = float(np.mean(rms_100[idx : idx + w15]))
        jump = after - before * 1.15
        if jump > max_jump:
            max_jump = jump
            drop_time = round(t_sec, 2)

    # Top climax windows (non-overlapping 3s windows)
    energy_timeline = []
    step_frames = max(10, int(round(energy_step * 100)))
    for f0 in range(0, len(rms_100), step_frames):
        f1 = min(len(rms_100), f0 + step_frames)
        if f1 > f0:
            energy_timeline.append(
                {
                    "sec": round(f0 / 100.0, 2),
                    "rms": round(float(np.mean(rms_100[f0:f1])), 4),
                }
            )

    climax_peaks = sorted(energy_timeline, key=lambda x: x["rms"], reverse=True)[:5]
    climax_peaks.sort(key=lambda x: x["sec"])

    strong_beats = sorted(beats, key=lambda b: b["strength"], reverse=True)[:20]
    strong_beats.sort(key=lambda b: b["time"])

    cut_plan = build_cut_plan(
        duration=duration,
        beats=beats,
        drop_time=drop_time,
        min_clip=min_clip,
        max_clip=max_clip,
        target_clips=target_clips,
    )

    return {
        "file": str(media_path.resolve()),
        "duration_sec": round(duration, 3),
        "bpm": bpm,
        "drop_time": drop_time,
        "beat_count": len(beats),
        "strong_beats": strong_beats,
        "climax_peaks": climax_peaks,
        "cut_plan": cut_plan,
        "energy_timeline": energy_timeline,
        "beat_times": beat_times,
    }


def write_srt_markers(analysis: dict, srt_path: Path) -> None:
    entries: list[tuple[float, str]] = []
    drop_t = analysis.get("drop_time")
    if drop_t is not None:
        entries.append((float(drop_t), "[DROP] Main Energy Hit"))
    for cut in analysis.get("cut_plan") or []:
        entries.append(
            (
                float(cut["start"]),
                f"[CUT #{cut['clip_index']:02d}] dur={cut['duration']:.2f}s ({cut['end_marker']})",
            )
        )
    entries.sort(key=lambda x: x[0])

    lines: list[str] = []
    for idx, (t, label) in enumerate(entries, start=1):
        lines.append(str(idx))
        lines.append(f"{format_srt_time(t)} --> {format_srt_time(t + 0.45)}")
        lines.append(label)
        lines.append("")
    srt_path.parent.mkdir(parents=True, exist_ok=True)
    srt_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    configure_stdout()
    parser = argparse.ArgumentParser(
        description="Analyze audio/video BPM, Drop time, beats, and generate beat-synced cut plan JSON"
    )
    parser.add_argument("media_file", type=Path, help="Input audio (MP3/WAV/M4A/FLAC) or video (MP4/MOV)")
    parser.add_argument("--out-json", type=Path, default=None, help="Output analysis JSON path")
    parser.add_argument("--srt-markers", type=Path, default=None, help="Optional .srt cut/drop marker export")
    parser.add_argument("--energy-step", type=float, default=2.0, help="Energy timeline bin size in seconds (default: 2.0)")
    parser.add_argument("--min-clip", type=float, default=2.0, help="Minimum clip duration in cut_plan (default: 2.0s)")
    parser.add_argument("--max-clip", type=float, default=5.0, help="Maximum clip duration in cut_plan (default: 5.0s)")
    parser.add_argument("--target-clips", type=int, default=None, help="Optional target number of cuts across full track")
    parser.add_argument("--sensitivity", type=float, default=1.15, help="Beat peak threshold in std units (default: 1.15)")
    args = parser.parse_args()

    if not args.media_file.exists():
        raise SystemExit(f"ERROR: Media file not found: {args.media_file}")

    info = analyze_audio(
        args.media_file,
        energy_step=args.energy_step,
        min_clip=args.min_clip,
        max_clip=args.max_clip,
        target_clips=args.target_clips,
        sensitivity=args.sensitivity,
    )

    out_json = args.out_json or args.media_file.with_name(f"{args.media_file.stem}_beat_analysis.json")
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"[ANALYZED] {args.media_file.name}: dur={info['duration_sec']}s | "
        f"BPM={info['bpm']} | drop={info['drop_time']}s | "
        f"beats={info['beat_count']} | cuts={len(info['cut_plan'])}"
    )
    print(f"[SAVED]    {out_json}")

    if args.srt_markers:
        write_srt_markers(info, args.srt_markers)
        print(f"[MARKERS]  {args.srt_markers}")


if __name__ == "__main__":
    main()
