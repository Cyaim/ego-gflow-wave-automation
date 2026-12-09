#!/usr/bin/env python3
"""
Manifest static validator & wave splitter for ego(lite) + gflow batch workflows.

Validates common pre-submit errors (zero credit spend) before splitting a master
JSON task list into right-sized wave manifests (`wave_01_manifest.json`, ...):
  - Mutually exclusive i2v frames vs r2v reference images/entities
  - end_frame without initial_frame
  - Video aspect restriction (9:16 or 16:9 only)
  - Active vs retired model checks (flags omni-flash / veo-fast / veo-quality)
  - Model reference caps & duration ranges (omni-1.2-flash 3-15s, <=10s w/ end_frame)
  - 1-to-1 reference_entities <-> reference_entity_names pairing for video r2v
  - Video clip mistakenly placed in r2v reference_images (directs to video_edit)
  - Missing local reference file paths
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

VALID_KINDS = {"image", "video", "video_extend", "video_edit"}
IMAGE_ASPECTS = {"1:1", "9:16", "16:9", "4:3", "3:4"}
VIDEO_ASPECTS = {"9:16", "16:9"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".3gp", ".avi", ".mkv", ".webm"}
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

IMAGE_MODELS = {
    "nano2": {"ref_cap": 10, "retired": False},
    "nano21": {"ref_cap": 10, "retired": False},
    "nano2.1": {"ref_cap": 10, "retired": False},
    "nano-2.1": {"ref_cap": 10, "retired": False},
    "narwhal": {"ref_cap": 10, "retired": False},
    "nano-pro": {"ref_cap": 10, "retired": False},
    "gem_pix_2": {"ref_cap": 10, "retired": False},
    "nano2-lite": {"ref_cap": 3, "retired": False},
    "harbor_seal": {"ref_cap": 3, "retired": False},
    "image4": {"ref_cap": 3, "retired": True, "reason": "no longer in Flow menu / unported on flow.google.com"},
    "imagen4": {"ref_cap": 3, "retired": True, "reason": "no longer in Flow menu / unported on flow.google.com"},
}

VIDEO_MODELS = {
    "omni-1.2-flash": {"ref_cap": 7, "durations": set(range(3, 16)), "resolutions": {"360p", "720p"}, "retired": False},
    "omni-1.2": {"ref_cap": 7, "durations": set(range(3, 16)), "resolutions": {"360p", "720p"}, "retired": False},
    "omni_1_2_flash": {"ref_cap": 7, "durations": set(range(3, 16)), "resolutions": {"360p", "720p"}, "retired": False},
    "veo-lite": {"ref_cap": 3, "durations": {4, 6, 8}, "resolutions": set(), "retired": False},
    "veo_3_1_lite": {"ref_cap": 3, "durations": {4, 6, 8}, "resolutions": set(), "retired": False},
    "veo_lite": {"ref_cap": 3, "durations": {4, 6, 8}, "resolutions": set(), "retired": False},
    "veo-lite-lp": {"ref_cap": 3, "durations": {4, 6, 8}, "resolutions": set(), "retired": False},
    "veo_3_1_lite_lower_priority": {"ref_cap": 3, "durations": {4, 6, 8}, "resolutions": set(), "retired": False},
    "omni-flash": {"ref_cap": 7, "durations": {4, 6, 8, 10}, "resolutions": {"360p", "720p"}, "retired": True, "reason": "retires_on 2026-12-07; use omni-1.2-flash"},
    "omni_flash": {"ref_cap": 7, "durations": {4, 6, 8, 10}, "resolutions": {"360p", "720p"}, "retired": True, "reason": "retires_on 2026-12-07; use omni-1.2-flash"},
    "veo-fast": {"ref_cap": 3, "durations": {4, 6, 8}, "resolutions": set(), "retired": True, "reason": "retires_on 2026-12-07; use veo-lite"},
    "veo_fast": {"ref_cap": 3, "durations": {4, 6, 8}, "resolutions": set(), "retired": True, "reason": "retires_on 2026-12-07; use veo-lite"},
    "veo-quality": {"ref_cap": 0, "durations": {4, 6, 8}, "resolutions": set(), "retired": True, "reason": "retires_on 2026-12-07; use omni-1.2-flash or veo-lite"},
    "veo_quality": {"ref_cap": 0, "durations": {4, 6, 8}, "resolutions": set(), "retired": True, "reason": "retires_on 2026-12-07; use omni-1.2-flash or veo-lite"},
}


def configure_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def is_uuid(val: str) -> bool:
    return bool(UUID_RE.match(val.strip()))


def resolve_local_ref(ref: str, base_dir: Path) -> Path | None:
    p = Path(ref)
    if p.exists():
        return p.resolve()
    cand = base_dir / ref
    if cand.exists():
        return cand.resolve()
    return None


def validate_item(
    item: dict,
    idx: int,
    base_dir: Path,
    skip_file_check: bool,
    allow_retired: bool,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    cid = str(item.get("id") or f"item#{idx + 1}")
    kind = str(item.get("kind") or "image").strip().lower()
    if kind not in VALID_KINDS:
        errors.append(f"[{cid}] Invalid kind={kind!r}; expected one of {sorted(VALID_KINDS)}")
        return errors, warnings

    prompt = (item.get("prompt") or "").strip()
    if not prompt:
        errors.append(f"[{cid}] Missing non-empty `prompt`.")

    if not (item.get("output_filename") or "").strip():
        warnings.append(f"[{cid}] Missing `output_filename`; runner will auto-name output.")

    refs = list(item.get("reference_images") or [])
    ent_ids = list(item.get("reference_entities") or [])
    ent_names = list(item.get("reference_entity_names") or [])

    if not skip_file_check:
        for field in ("initial_frame", "end_frame", "source"):
            val = item.get(field)
            if val and isinstance(val, str) and not is_uuid(val):
                if resolve_local_ref(val, base_dir) is None:
                    errors.append(f"[{cid}] Local `{field}` file not found: {val}")
        for r in refs:
            if isinstance(r, str) and not is_uuid(r):
                if resolve_local_ref(r, base_dir) is None:
                    errors.append(f"[{cid}] Local reference image not found: {r}")

    if kind == "image":
        model = str(item.get("model") or "nano2").strip().lower()
        aspect = str(item.get("aspect") or "16:9").strip()
        count = item.get("count", 1)
        if aspect not in IMAGE_ASPECTS:
            errors.append(f"[{cid}] Invalid image aspect={aspect!r}; allowed: {sorted(IMAGE_ASPECTS)}")
        if not isinstance(count, int) or not (1 <= count <= 4):
            errors.append(f"[{cid}] Image `count` must be an integer 1..4 (got {count!r})")

        spec = IMAGE_MODELS.get(model)
        if not spec:
            warnings.append(f"[{cid}] Unrecognized image model {model!r}; verify via `gflow models list`.")
        else:
            if spec["retired"]:
                msg = f"[{cid}] Image model {model!r} is retired/unsupported ({spec['reason']})."
                (warnings if allow_retired else errors).append(msg)
            total_refs = len(refs) + len(ent_ids)
            if total_refs > spec["ref_cap"]:
                errors.append(f"[{cid}] Too many image refs ({total_refs} > cap {spec['ref_cap']} for {model}).")

        if ent_ids and ent_names and len(ent_ids) != len(ent_names):
            errors.append(f"[{cid}] `reference_entities` ({len(ent_ids)}) and `reference_entity_names` ({len(ent_names)}) length mismatch.")
        if ent_ids and not item.get("project"):
            warnings.append(f"[{cid}] Using `reference_entities` without `project`: flow.google.com requires the entity's project ID.")

    elif kind == "video":
        mode = str(item.get("mode") or "").strip().lower()
        model = str(item.get("model") or "omni-1.2-flash").strip().lower()
        aspect = str(item.get("aspect") or "16:9").strip()
        count = item.get("count", 1)
        duration = item.get("duration")
        resolution = item.get("resolution")
        init_f = item.get("initial_frame")
        end_f = item.get("end_frame")

        if aspect not in VIDEO_ASPECTS:
            errors.append(f"[{cid}] Invalid video aspect={aspect!r}; Flow video supports ONLY 9:16 or 16:9.")
        if not isinstance(count, int) or not (1 <= count <= 4):
            errors.append(f"[{cid}] Video `count` must be 1..4 (got {count!r})")
        if end_f and not init_f:
            errors.append(f"[{cid}] `end_frame` requires `initial_frame`.")
        if (init_f or end_f) and (refs or ent_ids):
            errors.append(f"[{cid}] Mutually exclusive inputs: cannot combine `initial_frame`/`end_frame` with `reference_images`/`reference_entities`.")

        for r in refs:
            if isinstance(r, str) and Path(r).suffix.lower() in VIDEO_EXTS:
                errors.append(f"[{cid}] Video file {r!r} cannot be passed in `reference_images` (r2v). Use `kind: \"video_edit\"` with `source`.")

        if ent_ids:
            if mode == "t2v" or mode == "i2v":
                errors.append(f"[{cid}] Character `reference_entities` require `mode: \"r2v\"` on flow.google.com (not {mode!r}).")
            if len(ent_ids) != len(ent_names):
                errors.append(f"[{cid}] Video r2v requires 1-to-1 `reference_entities` ({len(ent_ids)}) and `reference_entity_names` ({len(ent_names)}).")

        spec = VIDEO_MODELS.get(model)
        if not spec:
            warnings.append(f"[{cid}] Unrecognized video model {model!r}; verify via `gflow models list`.")
        else:
            if spec["retired"]:
                msg = f"[{cid}] Video model {model!r} is retired ({spec['reason']})."
                (warnings if allow_retired else errors).append(msg)
            total_refs = len(refs) + len(ent_ids)
            if total_refs > spec["ref_cap"]:
                errors.append(f"[{cid}] Video refs+entities ({total_refs}) exceed cap {spec['ref_cap']} for {model}.")
            if duration is not None:
                if not isinstance(duration, int) or duration not in spec["durations"]:
                    errors.append(f"[{cid}] Invalid duration={duration!r} for {model}; allowed: {sorted(spec['durations'])}.")
                elif end_f and model.startswith("omni") and duration > 10:
                    errors.append(f"[{cid}] {model} with `end_frame` allows duration <= 10s (got {duration}s).")
            if resolution:
                if not spec["resolutions"]:
                    errors.append(f"[{cid}] Model {model!r} does not expose a `--resolution` control (remove `resolution`).")
                elif str(resolution).lower() not in spec["resolutions"]:
                    errors.append(f"[{cid}] Invalid resolution={resolution!r} for {model}; allowed: {sorted(spec['resolutions'])}.")

        if item.get("max_credits") is None:
            warnings.append(f"[{cid}] No per-item `max_credits` set; ensure you pass `--max-credits` when running billed videos.")

    elif kind == "video_extend":
        if not item.get("source"):
            errors.append(f"[{cid}] `video_extend` requires `source` (local video file or Flow clip UUID).")
        dur = item.get("duration")
        if dur is not None and (not isinstance(dur, int) or not (3 <= dur <= 10)):
            errors.append(f"[{cid}] `video_extend` duration must be 3..10s (got {dur!r}).")
        if len(refs) > 3:
            errors.append(f"[{cid}] `video_extend` supports at most 3 `reference_images` (got {len(refs)}).")

    elif kind == "video_edit":
        src = item.get("source")
        if not src:
            errors.append(f"[{cid}] `video_edit` requires `source` (local clip or Flow UUID).")
        if src and is_uuid(str(src)) and refs:
            errors.append(f"[{cid}] `video_edit` with a Flow media UUID refuses `reference_images`; download the clip locally first.")
        if len(refs) > 5:
            errors.append(f"[{cid}] `video_edit` supports at most 5 `reference_images` (got {len(refs)}).")

    return errors, warnings


def chunk_list(items: list[dict], size: int) -> list[list[dict]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def main() -> None:
    configure_stdout()
    parser = argparse.ArgumentParser(description="Validate and split a master task manifest into Wave JSON files")
    parser.add_argument("manifest", type=Path, help="Master JSON array of image/video tasks")
    parser.add_argument("--wave-size", type=int, default=3, help="Tasks per wave (default: 3; recommended 3-5 images / 2-3 videos)")
    parser.add_argument("--out-dir", type=Path, default=Path("./waves"), help="Directory to write wave_NN_manifest.json files")
    parser.add_argument("--prefix", default="wave", help="Output filename prefix (default: wave)")
    parser.add_argument(
        "--separate-by-kind",
        action="store_true",
        help="Emit free image waves first, then billed video waves separately",
    )
    parser.add_argument("--skip-file-check", action="store_true", help="Skip checking whether local reference files exist yet")
    parser.add_argument("--allow-retired", action="store_true", help="Treat retired models as warnings instead of errors")
    parser.add_argument("--validate-only", action="store_true", help="Only validate without writing wave files")
    args = parser.parse_args()

    if args.wave_size < 1:
        raise SystemExit("ERROR: --wave-size must be >= 1.")
    if not args.manifest.exists():
        raise SystemExit(f"ERROR: Manifest not found: {args.manifest}")

    data = json.loads(args.manifest.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data:
        raise SystemExit("ERROR: Manifest root must be a non-empty JSON array.")

    base_dir = args.manifest.resolve().parent
    all_errors: list[str] = []
    all_warnings: list[str] = []
    seen_ids: set[str] = set()

    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            all_errors.append(f"[item#{idx + 1}] Entry must be a JSON object.")
            continue
        cid = str(item.get("id") or f"item#{idx + 1}")
        if cid in seen_ids:
            all_errors.append(f"[{cid}] Duplicate task `id`.")
        seen_ids.add(cid)
        errs, warns = validate_item(item, idx, base_dir, args.skip_file_check, args.allow_retired)
        all_errors.extend(errs)
        all_warnings.extend(warns)

    for w in all_warnings:
        print(f"[WARN] {w}")
    for e in all_errors:
        print(f"[ERR]  {e}")

    if all_errors:
        raise SystemExit(f"\nValidation FAILED with {len(all_errors)} error(s). Fix before spending credits.")

    print(f"[OK] Validated {len(data)} task(s) ({len(all_warnings)} warning(s)).")
    if args.validate_only:
        return

    args.out_dir.mkdir(parents=True, exist_ok=True)
    wave_groups: list[tuple[str, list[dict]]] = []
    if args.separate_by_kind:
        images = [x for x in data if str(x.get("kind") or "image").lower() == "image"]
        videos = [x for x in data if str(x.get("kind") or "image").lower() != "image"]
        if images:
            for chunk in chunk_list(images, args.wave_size):
                wave_groups.append(("img", chunk))
        if videos:
            for chunk in chunk_list(videos, args.wave_size):
                wave_groups.append(("vid", chunk))
    else:
        for chunk in chunk_list(data, args.wave_size):
            wave_groups.append(("", chunk))

    digits = max(2, len(str(len(wave_groups))))
    written: list[dict] = []
    for w_idx, (tag, chunk) in enumerate(wave_groups, start=1):
        suffix = f"_{tag}" if tag else ""
        fname = f"{args.prefix}_{w_idx:0{digits}d}{suffix}_manifest.json"
        out_path = args.out_dir / fname
        out_path.write_text(json.dumps(chunk, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        ids = [str(x.get("id")) for x in chunk]
        written.append({"wave": w_idx, "file": str(out_path), "count": len(chunk), "ids": ids})
        print(f"[WAVE {w_idx:0{digits}d}] {out_path} ({len(chunk)} items: {', '.join(ids)})")

    index_path = args.out_dir / f"{args.prefix}_plan.json"
    index_path.write_text(
        json.dumps(
            {
                "source_manifest": str(args.manifest.resolve()),
                "total_items": len(data),
                "wave_size": args.wave_size,
                "total_waves": len(written),
                "waves": written,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"\nSaved wave plan index ({math.ceil(len(data) / args.wave_size)} nominal waves): {index_path}")


if __name__ == "__main__":
    main()
