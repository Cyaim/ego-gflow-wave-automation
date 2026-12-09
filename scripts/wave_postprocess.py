#!/usr/bin/env python3
"""
Unified post-processor for completed `gflow` or `ego(lite)` wave result JSONs.

Responsibilities:
  1. Verify every delivered local file exists and meets minimum byte thresholds
     (flags tiny_file < 8 KB for images and < 50 KB for videos).
  2. Normalize & copy verified files into `--out-dir` with automatic `_archive_prev/`
     backup when overwriting an existing file.
  3. Optional `--recover-missing-videos`: calls credit-free `gflow download <media_id>`
     for `missing_media_ids` on video entries (warns to use ego(lite) for missing images).
  4. Optional credit-free upscales:
     - `--upscale-video-1080p` -> `gflow video upscale <media_id> --scale 1080p` (0 credits)
     - `--upscale-image-2k`    -> `gflow image upscale <media_id> --scale 2k` (0 Flow credits)
     (Never runs paid 4K upscale automatically.)
  5. Emits a clean `wave_report.json` summarizing SUCCESS / PARTIAL / RECONCILE_REQUIRED / FAILED.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}


def configure_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def archive_if_exists(dst: Path, out_dir: Path) -> None:
    if dst.exists():
        bak_dir = out_dir / "_archive_prev"
        bak_dir.mkdir(parents=True, exist_ok=True)
        ts_ms = int(time.time() * 1000)
        shutil.move(str(dst), str(bak_dir / f"{dst.stem}_{ts_ms}{dst.suffix}"))


def min_bytes_for(path: Path, override: int | None) -> int:
    if override is not None:
        return max(1, override)
    if path.suffix.lower() in VIDEO_EXTS:
        return 50_000
    if path.suffix.lower() in IMAGE_EXTS:
        return 1_024
    return 512


def run_gflow_json(cmd: list[str], timeout: int = 300) -> tuple[int, dict, str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    out = proc.stdout.strip()
    parsed: dict = {}
    if out:
        try:
            obj = json.loads(out)
            if isinstance(obj, dict):
                parsed = obj
        except json.JSONDecodeError:
            pass
    return proc.returncode, parsed, proc.stderr.strip() or out


def stage_file(src: Path, dst: Path, out_dir: Path, min_bytes: int) -> dict:
    if not src.exists():
        raise FileNotFoundError(f"Source file not found: {src}")
    size = src.stat().st_size
    if size < min_bytes:
        raise RuntimeError(f"File too small ({size} bytes < {min_bytes}): {src}")

    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.resolve() != dst.resolve():
        archive_if_exists(dst, out_dir)
        shutil.copy2(src, dst)

    warnings: list[str] = []
    if dst.suffix.lower() in IMAGE_EXTS and size < 8_192:
        warnings.append("tiny_file (<8KB)")
    return {
        "file": str(dst.resolve()),
        "size_mb": round(size / 1_048_576, 3),
        "size_bytes": size,
        "warnings": warnings,
    }


def main() -> None:
    configure_stdout()
    parser = argparse.ArgumentParser(
        description="Unified post-processor for gflow & ego(lite) wave result JSON"
    )
    parser.add_argument("result_json", type=Path, help="Wave result JSON produced by gflow_wave_runner or ego_wave_bridge")
    parser.add_argument("--out-dir", type=Path, default=Path("./final"), help="Clean destination folder for verified outputs")
    parser.add_argument("--report-json", type=Path, default=None, help="Optional path to save normalized wave report JSON")
    parser.add_argument("--min-bytes", type=int, default=None, help="Override minimum valid file size in bytes")
    parser.add_argument(
        "--recover-missing-videos",
        action="store_true",
        help="Run credit-free `gflow download <media_id>` for missing video media IDs",
    )
    parser.add_argument(
        "--upscale-video-1080p",
        action="store_true",
        help="Run credit-free `gflow video upscale <media_id> --scale 1080p` on delivered video media IDs",
    )
    parser.add_argument(
        "--upscale-image-2k",
        action="store_true",
        help="Run zero-credit `gflow image upscale <media_id> --scale 2k` on delivered image media IDs",
    )
    parser.add_argument("--profile", default=None, help="Optional gflow profile name for recovery/upscale calls")
    args = parser.parse_args()

    if not args.result_json.exists():
        raise SystemExit(f"ERROR: Result JSON not found: {args.result_json}")

    items = json.loads(args.result_json.read_text(encoding="utf-8"))
    if not isinstance(items, list):
        raise SystemExit("ERROR: Result JSON root must be an array.")

    gflow_bin = shutil.which("gflow")
    if (args.recover_missing_videos or args.upscale_video_1080p or args.upscale_image_2k) and not gflow_bin:
        raise SystemExit("ERROR: `gflow` not found in PATH for recovery/upscale operations.")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    report_items: list[dict] = []

    for idx, item in enumerate(items):
        cid = str(item.get("id") or f"item#{idx + 1}")
        kind = str(item.get("kind") or "image").lower()
        status = str(item.get("status") or "FAILED").upper()
        media_ids = list(item.get("media_ids") or [])
        missing_ids = list(item.get("missing_media_ids") or [])

        rec: dict = {
            "id": cid,
            "kind": kind,
            "engine": item.get("engine"),
            "upstream_status": status,
            "status": status,
            "charged": item.get("charged", "no"),
            "next_action": item.get("next_action"),
            "files": [],
            "recovered": [],
            "upscaled": [],
            "missing_media_ids": missing_ids,
            "warnings": [],
            "error": item.get("error"),
        }

        if status == "RECONCILE_REQUIRED":
            rec["warnings"].append("DO NOT auto-resend; reconcile in Flow project / `gflow data list` first.")
            print(f"[RECONCILE] {cid} | charged={rec['charged']} | op={item.get('operation_id')}")
            report_items.append(rec)
            continue

        # Collect candidate local files
        raw_paths = list(item.get("local_paths") or [])
        if not raw_paths and item.get("local_path"):
            raw_paths = [item["local_path"]]

        desired_name = item.get("output_filename")
        for p_idx, raw_p in enumerate(raw_paths):
            src = Path(raw_p)
            if desired_name:
                if len(raw_paths) == 1:
                    dst_name = desired_name
                else:
                    dn = Path(desired_name)
                    dst_name = f"{dn.stem}_{p_idx + 1:02d}{dn.suffix or src.suffix}"
            else:
                dst_name = src.name
            dst = args.out_dir / dst_name
            try:
                staged = stage_file(src, dst, args.out_dir, min_bytes_for(dst, args.min_bytes))
                rec["files"].append(staged)
                rec["warnings"].extend(staged["warnings"])
                print(f"[OK   {cid}] {Path(staged['file']).name} ({staged['size_mb']} MB)")
            except Exception as exc:
                rec["status"] = "FAILED"
                rec["error"] = str(exc)
                print(f"[FAIL {cid}] {exc}")

        # Handle missing_media_ids
        if missing_ids:
            if kind == "image":
                msg = (
                    f"Missing {len(missing_ids)} image(s): {missing_ids}. "
                    "`gflow download` recovers videos only; use `ego_wave_bridge.py emit-harvest` to download from Flow."
                )
                rec["warnings"].append(msg)
                print(f"[WARN {cid}] {msg}")
            elif args.recover_missing_videos and gflow_bin:
                still_missing = []
                for mid in missing_ids:
                    cmd = [gflow_bin, "download", str(mid), "--out-dir", str(args.out_dir.resolve()), "--json"]
                    if args.profile:
                        cmd += ["--profile", args.profile]
                    rc, body, detail = run_gflow_json(cmd)
                    if rc == 0:
                        rec["recovered"].append({"media_id": mid, "result": body})
                        print(f"[RECOVERED {cid}] video media_id={mid}")
                    else:
                        still_missing.append(mid)
                        rec["warnings"].append(f"Failed recovering video {mid}: {detail[:300]}")
                        print(f"[WARN {cid}] Recovery failed for {mid}: {detail[:200]}")
                rec["missing_media_ids"] = still_missing

        # Optional zero-credit upscales
        if args.upscale_video_1080p and kind.startswith("video") and media_ids and gflow_bin:
            for mid in media_ids:
                cmd = [
                    gflow_bin, "video", "upscale", str(mid),
                    "--scale", "1080p",
                    "--out-dir", str(args.out_dir.resolve()),
                    "--json",
                ]
                if args.profile:
                    cmd += ["--profile", args.profile]
                rc, body, detail = run_gflow_json(cmd, timeout=600)
                if rc == 0:
                    rec["upscaled"].append({"media_id": mid, "scale": "1080p", "result": body})
                    print(f"[1080P {cid}] media_id={mid} exported (0 credits)")
                else:
                    rec["warnings"].append(f"1080p upscale skipped/failed for {mid}: {detail[:250]}")
                    print(f"[WARN {cid}] 1080p upscale failed for {mid}: {detail[:180]}")

        if args.upscale_image_2k and kind == "image" and media_ids and gflow_bin:
            for mid in media_ids:
                cmd = [
                    gflow_bin, "image", "upscale", str(mid),
                    "--scale", "2k",
                    "--out-dir", str(args.out_dir.resolve()),
                    "--json",
                ]
                if args.profile:
                    cmd += ["--profile", args.profile]
                rc, body, detail = run_gflow_json(cmd, timeout=300)
                if rc == 0:
                    rec["upscaled"].append({"media_id": mid, "scale": "2k", "result": body})
                    print(f"[2K    {cid}] media_id={mid} upscaled (0 Flow credits)")
                else:
                    rec["warnings"].append(f"2k upscale failed for {mid}: {detail[:250]}")
                    print(f"[WARN {cid}] 2k upscale failed for {mid}: {detail[:180]}")

        if rec["status"] == "SUCCESS" and not rec["files"]:
            rec["status"] = "FAILED"
            rec["error"] = rec["error"] or "Marked SUCCESS upstream but zero files were verified on disk."

        report_items.append(rec)

    ok_n = sum(1 for r in report_items if r["status"] == "SUCCESS")
    rec_n = sum(1 for r in report_items if r["status"] in ("RECONCILE_REQUIRED", "PARTIAL"))
    fail_n = len(report_items) - ok_n - rec_n

    summary = {
        "source_result_json": str(args.result_json.resolve()),
        "out_dir": str(args.out_dir.resolve()),
        "counts": {"total": len(report_items), "success": ok_n, "reconcile_or_partial": rec_n, "failed": fail_n},
        "items": report_items,
    }

    print("\n=== WAVE POST-PROCESS SUMMARY ===")
    print(f"Succeeded: {ok_n}/{len(report_items)} | Reconcile/Partial: {rec_n} | Failed: {fail_n}")
    if args.report_json:
        args.report_json.parent.mkdir(parents=True, exist_ok=True)
        args.report_json.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Saved report: {args.report_json}")

    if fail_n > 0 or rec_n > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
