#!/usr/bin/env python3
"""
Automated media QC helper for ego(lite) + gflow video & image waves:
  1. Audits resolution, fps, duration, and audio presence via ffprobe (videos) or Pillow (images)
  2. Safely extracts a representative video frame (clamped to duration - 0.15s so short clips never crash)
  3. Stitches a labeled Contact Sheet JPG with CJK-safe binary-search truncation and red error tiles
  4. Optionally writes a structured `--audit-json` report for automated Agent review
"""

from __future__ import annotations

import argparse
import io
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    raise SystemExit("ERROR: Pillow is required. Install dependencies with:\n  pip install -r requirements.txt")

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
LANCZOS = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)


def configure_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def require_ffmpeg_tools() -> None:
    missing = [tool for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)]
    if missing:
        raise SystemExit(
            f"ERROR: Missing required CLI tool(s) in PATH: {', '.join(missing)}.\n"
            "  Windows: winget install Gyan.FFmpeg\n"
            "  macOS:   brew install ffmpeg\n"
            "  Linux:   sudo apt install ffmpeg"
        )


def probe_video(path: Path) -> tuple[str, float | None, bool, dict]:
    raw = subprocess.check_output(
        [
            "ffprobe",
            "-v", "error",
            "-show_entries", "stream=codec_type,width,height,r_frame_rate",
            "-show_entries", "format=duration",
            "-of", "json",
            str(path),
        ],
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    info = json.loads(raw)
    streams = info.get("streams") or []
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    dur_raw = (info.get("format") or {}).get("duration")
    duration = float(dur_raw) if dur_raw is not None else None
    w = v_stream.get("width")
    h = v_stream.get("height")
    fps = v_stream.get("r_frame_rate")

    summary = f"video | {w}x{h} | fps={fps} | dur={duration:.2f}s" if duration is not None else f"video | {w}x{h} | fps={fps}"
    if not has_audio:
        summary += " [NO AUDIO]"
    meta = {
        "kind": "video",
        "width": w,
        "height": h,
        "fps": fps,
        "duration_sec": round(duration, 3) if duration is not None else None,
        "has_audio": has_audio,
    }
    return summary, duration, has_audio, meta


def extract_video_frame(path: Path, t_sec: float, duration: float | None) -> Image.Image:
    safe_t = t_sec
    if duration is not None and duration > 0:
        safe_t = min(t_sec, max(0.0, duration - 0.15))

    for candidate_t in (safe_t, 0.0):
        raw = subprocess.check_output(
            [
                "ffmpeg",
                "-v", "error",
                "-ss", f"{candidate_t:.3f}",
                "-i", str(path),
                "-frames:v", "1",
                "-f", "image2pipe",
                "-vcodec", "mjpeg",
                "-",
            ]
        )
        if raw:
            return Image.open(io.BytesIO(raw)).convert("RGB")
    raise RuntimeError("ffmpeg returned 0 bytes for frame extraction")


def load_label_font(size: int = 15):
    for candidate in (
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/System/Library/Fonts/PingFang.ttc",
    ):
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size)
            except Exception:
                pass
    return ImageFont.load_default()


def truncate_label(draw: ImageDraw.ImageDraw, text: str, font, max_px: int) -> str:
    if draw.textlength(text, font=font) <= max_px:
        return text
    ellipsis = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(text[:mid] + ellipsis, font=font) <= max_px:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ellipsis


def collect_files(media_dir: Path, glob_expr: str) -> list[Path]:
    seen: set[Path] = set()
    files: list[Path] = []
    patterns = [p.strip() for p in glob_expr.split(",") if p.strip()]
    for pat in patterns:
        for fp in sorted(media_dir.glob(pat)):
            if fp.is_file() and fp not in seen:
                seen.add(fp)
                files.append(fp)
    files.sort(key=lambda p: p.name.lower())
    return files


def resolve_tile_height(tw: int, aspect: str, first_img: Image.Image | None) -> int:
    if aspect == "16:9":
        return int(tw * 9 / 16)
    if aspect == "9:16":
        return int(tw * 16 / 9)
    if aspect == "1:1":
        return tw
    if first_img is not None and first_img.width > 0:
        ratio = first_img.height / first_img.width
        clamped = max(0.4, min(1.8, ratio))
        return max(120, int(tw * clamped))
    return int(tw * 9 / 16)


def make_error_tile(tw: int, img_h: int, msg: str, font) -> Image.Image:
    tile = Image.new("RGB", (tw, img_h), (48, 16, 18))
    d = ImageDraw.Draw(tile)
    d.text((12, img_h // 2 - 18), "[QC ERROR]", fill=(255, 110, 110), font=font)
    d.text((12, img_h // 2 + 4), truncate_label(d, msg, font, tw - 24), fill=(240, 200, 200), font=font)
    return tile


def main() -> None:
    configure_stdout()
    parser = argparse.ArgumentParser(description="Batch ffprobe/image audit + contact-sheet frame QC")
    parser.add_argument("media_dir", type=Path, help="Folder containing generated video or image outputs")
    parser.add_argument(
        "--glob",
        default="*.mp4,*.mov,*.png,*.jpg,*.jpeg,*.webp",
        help="Comma-separated glob patterns (default: *.mp4,*.mov,*.png,*.jpg,*.jpeg,*.webp)",
    )
    parser.add_argument("--time", type=float, default=2.0, help="Frame extraction timestamp in seconds for videos")
    parser.add_argument("--cols", type=int, default=4, help="Columns in contact sheet (default: 4)")
    parser.add_argument("--tile-width", type=int, default=360, help="Tile width in pixels")
    parser.add_argument("--aspect", choices=["auto", "16:9", "9:16", "1:1"], default="auto", help="Tile aspect ratio")
    parser.add_argument("--out", type=Path, default=Path("./qc_contact_sheet.jpg"), help="Output contact sheet JPG path")
    parser.add_argument("--audit-json", type=Path, default=None, help="Optional JSON audit report path")
    args = parser.parse_args()

    if not args.media_dir.exists():
        raise SystemExit(f"ERROR: Directory not found: {args.media_dir}")

    files = collect_files(args.media_dir, args.glob)
    out_resolved = args.out.resolve()
    files = [f for f in files if f.resolve() != out_resolved]
    if not files:
        raise SystemExit(f"No files matching {args.glob} in {args.media_dir}")

    has_videos = any(fp.suffix.lower() not in IMAGE_EXTS for fp in files)
    if has_videos:
        require_ffmpeg_tools()

    font = load_label_font(15)
    frames: list[tuple[Path, Image.Image | None, str | None]] = []
    audit_records: list[dict] = []
    first_valid: Image.Image | None = None
    error_count = 0

    for idx, fp in enumerate(files):
        size_bytes = fp.stat().st_size
        size_mb = size_bytes / 1_048_576
        ext = fp.suffix.lower()
        try:
            if ext in IMAGE_EXTS:
                with Image.open(fp) as im:
                    frame = im.convert("RGB")
                info = f"image | {frame.width}x{frame.height} | {ext.lstrip('.').upper()}"
                meta = {"kind": "image", "width": frame.width, "height": frame.height, "format": ext.lstrip(".").upper()}
            else:
                info, duration, _, meta = probe_video(fp)
                frame = extract_video_frame(fp, args.time, duration)
            print(f"[{idx + 1:02d}/{len(files):02d}] {fp.name} ({size_mb:.2f} MB) -> {info}")
            if first_valid is None:
                first_valid = frame
            frames.append((fp, frame, None))
            audit_records.append(
                {"file": str(fp.resolve()), "name": fp.name, "status": "OK", "size_bytes": size_bytes, **meta}
            )
        except Exception as exc:
            error_count += 1
            print(f"[{idx + 1:02d}/{len(files):02d}] {fp.name} ({size_mb:.2f} MB) -> [ERROR] {exc}")
            frames.append((fp, None, str(exc)))
            audit_records.append(
                {"file": str(fp.resolve()), "name": fp.name, "status": "ERROR", "size_bytes": size_bytes, "error": str(exc)}
            )

    tw = args.tile_width
    img_h = resolve_tile_height(tw, args.aspect, first_valid)
    label_h = 28
    th = img_h + label_h
    cols = max(1, min(args.cols, len(files)))
    rows = math.ceil(len(files) / cols)

    sheet = Image.new("RGB", (cols * tw, rows * th), (16, 16, 20))
    draw = ImageDraw.Draw(sheet)

    for idx, (fp, frame, err) in enumerate(frames):
        r, c = divmod(idx, cols)
        x0, y0 = c * tw, r * th
        if frame is not None:
            thumb = frame.copy()
            thumb.thumbnail((tw, img_h), LANCZOS)
            sheet.paste(thumb, (x0 + (tw - thumb.width) // 2, y0 + (img_h - thumb.height) // 2))
            label_color = (255, 224, 130)
        else:
            err_tile = make_error_tile(tw, img_h, err or "Decode failed", font)
            sheet.paste(err_tile, (x0, y0))
            label_color = (255, 110, 110)

        draw.rectangle([x0, y0 + img_h, x0 + tw, y0 + th], fill=(10, 10, 14))
        label = truncate_label(draw, fp.stem, font, tw - 16)
        draw.text((x0 + 8, y0 + img_h + 5), label, fill=label_color, font=font)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(args.out, quality=90)
    print(f"\nSaved QC contact sheet ({len(files)} items, {error_count} errors): {args.out}")

    if args.audit_json:
        args.audit_json.parent.mkdir(parents=True, exist_ok=True)
        args.audit_json.write_text(
            json.dumps(
                {
                    "media_dir": str(args.media_dir.resolve()),
                    "contact_sheet": str(args.out.resolve()),
                    "total": len(files),
                    "errors": error_count,
                    "items": audit_records,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"Saved QC audit JSON: {args.audit_json}")

    if error_count > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
