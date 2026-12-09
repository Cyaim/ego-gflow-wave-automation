#!/usr/bin/env python3
"""
Bill-safe wave runner for `gflow` CLI (Google Flow: Nano Banana / Omni 1.2 / Veo Lite).

Features:
  - Builds verified `gflow image|video` commands with `--json` output
  - Enforces `--max-credits` cap on billed video tasks before submitting
  - Anti-bot jitter delay between wave items (`--jitter 2-5`)
  - Parses RFC 9457 error envelopes (`charged`, `next_action`, `retryable`, `operation_id`, `docs`)
  - Idempotent `--resume`: NEVER re-submits items already `SUCCESS` or `RECONCILE_REQUIRED`
  - Emits normalized `wave_result.json` + safe `retry_manifest.json` (`charged == "no"` only)
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

BILLED_KINDS = {"video", "video_extend", "video_edit"}


def configure_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def parse_jitter(spec: str) -> tuple[float, float]:
    s = spec.strip()
    if not s or s == "0":
        return 0.0, 0.0
    if "-" in s:
        a, b = s.split("-", 1)
        lo, hi = float(a), float(b)
        return (min(lo, hi), max(lo, hi))
    val = float(s)
    return 0.0, max(0.0, val)


def load_config(path: Path | None) -> dict:
    if path is None:
        return {}
    if not path.exists():
        raise SystemExit(f"ERROR: Config file not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def parse_json_output(raw: str) -> dict | None:
    text = raw.strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {"raw": obj}
    except json.JSONDecodeError:
        pass
    # Fallback: scan lines from bottom for last JSON object
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    return None


def build_gflow_command(
    gflow_bin: str,
    item: dict,
    out_dir: Path,
    defaults: dict,
    cli_max_credits: int | None,
    allow_uncapped_video: bool,
) -> list[str]:
    kind = str(item.get("kind") or "image").strip().lower()
    cid = str(item.get("id") or "item")
    prompt = str(item.get("prompt") or "").strip()
    if not prompt:
        raise ValueError(f"[{cid}] Empty prompt")

    profile = item.get("profile") or defaults.get("profile")
    project = item.get("project") or defaults.get("project")
    project_name = item.get("project_name") or defaults.get("project_name")
    visibility = item.get("browser_visibility") or defaults.get("browser_visibility")
    out_name = item.get("output_filename")

    if kind == "image":
        cmd = [gflow_bin, "image", "generate", "--json"]
        model = item.get("model") or defaults.get("default_image_model") or "nano2"
        aspect = item.get("aspect") or defaults.get("default_image_aspect") or "16:9"
        count = int(item.get("count") or 1)
        cmd += ["--model", str(model), "--aspect", str(aspect), "--count", str(count)]
        if count == 1 and out_name:
            cmd += ["--out-file", str((out_dir / out_name).resolve())]
        else:
            cmd += ["--out", str(out_dir.resolve())]
        for ref in item.get("reference_images") or []:
            cmd += ["--ref", str(ref)]
        for eid in item.get("reference_entities") or []:
            cmd += ["--reference-entity", str(eid)]
        for ename in item.get("reference_entity_names") or []:
            cmd += ["--reference-entity-name", str(ename)]
        if item.get("thinking_level"):
            cmd += ["--thinking-level", str(item["thinking_level"])]
        if item.get("ui_mode"):
            cmd += ["--ui-mode", str(item["ui_mode"])]
        if profile:
            cmd += ["--profile", str(profile)]
        if project:
            cmd += ["--project", str(project)]
        elif project_name:
            cmd += ["--project-name", str(project_name)]
        if visibility:
            cmd += ["--browser-visibility", str(visibility)]
        cmd.append(prompt)
        return cmd

    # Video family
    max_credits = item.get("max_credits")
    if max_credits is None:
        max_credits = cli_max_credits
    if max_credits is None:
        max_credits = defaults.get("default_max_credits_per_video")
    if max_credits is None and not allow_uncapped_video:
        raise ValueError(
            f"[{cid}] Billed {kind} requires `max_credits` (item field, --max-credits, or --allow-uncapped-video)."
        )

    if kind == "video":
        cmd = [gflow_bin, "video", "generate", "--json"]
        model = item.get("model") or defaults.get("default_video_model") or "omni-1.2-flash"
        aspect = item.get("aspect") or defaults.get("default_video_aspect") or "16:9"
        count = int(item.get("count") or 1)
        cmd += ["--model", str(model), "--aspect", str(aspect), "--count", str(count)]
        if item.get("duration") is not None:
            cmd += ["--duration", str(item["duration"])]
        if item.get("resolution"):
            cmd += ["--resolution", str(item["resolution"])]
        if item.get("initial_frame"):
            cmd += ["--initial-frame", str(item["initial_frame"])]
        if item.get("end_frame"):
            cmd += ["--end-frame", str(item["end_frame"])]
        for ref in item.get("reference_images") or []:
            cmd += ["--ref", str(ref)]
        for eid in item.get("reference_entities") or []:
            cmd += ["--reference-entity", str(eid)]
        for ename in item.get("reference_entity_names") or []:
            cmd += ["--reference-entity-name", str(ename)]
        if max_credits is not None:
            cmd += ["--max-credits", str(int(max_credits))]
        if out_name and count == 1:
            cmd += ["--out-file", str((out_dir / out_name).resolve())]
        else:
            cmd += ["--out-dir", str(out_dir.resolve())]
        if profile:
            cmd += ["--profile", str(profile)]
        if project:
            cmd += ["--project", str(project)]
        elif project_name:
            cmd += ["--project-name", str(project_name)]
        if visibility:
            cmd += ["--browser-visibility", str(visibility)]
        cmd.append(prompt)
        return cmd

    if kind == "video_extend":
        source = item.get("source")
        if not source:
            raise ValueError(f"[{cid}] video_extend requires `source`")
        cmd = [gflow_bin, "video", "extend", "--json", str(source), prompt]
        if item.get("duration") is not None:
            cmd += ["--duration", str(item["duration"])]
        if item.get("aspect"):
            cmd += ["--aspect", str(item["aspect"])]
        for ref in item.get("reference_images") or []:
            cmd += ["--ref", str(ref)]
        if max_credits is not None:
            cmd += ["--max-credits", str(int(max_credits))]
        if out_name:
            cmd += ["--out-file", str((out_dir / out_name).resolve())]
        else:
            cmd += ["--out-dir", str(out_dir.resolve())]
        if profile:
            cmd += ["--profile", str(profile)]
        if project:
            cmd += ["--project", str(project)]
        if visibility:
            cmd += ["--browser-visibility", str(visibility)]
        return cmd

    if kind == "video_edit":
        source = item.get("source")
        if not source:
            raise ValueError(f"[{cid}] video_edit requires `source`")
        cmd = [gflow_bin, "video", "edit", "--json", str(source), prompt]
        if item.get("model"):
            cmd += ["--model", str(item["model"])]
        if item.get("aspect"):
            cmd += ["--aspect", str(item["aspect"])]
        if item.get("resolution"):
            cmd += ["--resolution", str(item["resolution"])]
        for ref in item.get("reference_images") or []:
            cmd += ["--ref", str(ref)]
        if max_credits is not None:
            cmd += ["--max-credits", str(int(max_credits))]
        if out_name:
            cmd += ["--out-file", str((out_dir / out_name).resolve())]
        else:
            cmd += ["--out-dir", str(out_dir.resolve())]
        if profile:
            cmd += ["--profile", str(profile)]
        if project:
            cmd += ["--project", str(project)]
        return cmd

    raise ValueError(f"[{cid}] Unsupported kind: {kind!r}")


def extract_paths_and_ids(payload: dict) -> tuple[list[str], list[str], list[str]]:
    paths: list[str] = []
    media_ids: list[str] = []
    missing_ids: list[str] = list(payload.get("missing_media_ids") or [])

    for key in ("file", "path", "out_file", "output_path"):
        v = payload.get(key)
        if isinstance(v, str) and v.strip():
            paths.append(v.strip())
    for key in ("files", "paths", "outputs"):
        vals = payload.get(key)
        if isinstance(vals, list):
            for v in vals:
                if isinstance(v, str) and v.strip():
                    paths.append(v.strip())
                elif isinstance(v, dict):
                    p = v.get("path") or v.get("file")
                    if isinstance(p, str) and p.strip():
                        paths.append(p.strip())
                    mid = v.get("media_id") or v.get("id")
                    if isinstance(mid, str) and mid.strip():
                        media_ids.append(mid.strip())

    for key in ("media_id", "id"):
        v = payload.get(key)
        if isinstance(v, str) and v.strip() and v not in media_ids:
            media_ids.append(v.strip())
    for key in ("media_ids", "completed_media_ids"):
        vals = payload.get(key)
        if isinstance(vals, list):
            for v in vals:
                if isinstance(v, str) and v.strip() and v not in media_ids:
                    media_ids.append(v.strip())

    # Deduplicate preserving order
    paths = list(dict.fromkeys(paths))
    media_ids = list(dict.fromkeys(media_ids))
    missing_ids = list(dict.fromkeys(str(m) for m in missing_ids if m))
    return paths, media_ids, missing_ids


def classify_result(item: dict, rc: int, stdout: str, stderr: str) -> dict:
    cid = str(item.get("id") or "item")
    kind = str(item.get("kind") or "image").lower()
    payload = parse_json_output(stdout) or parse_json_output(stderr) or {}

    base = {
        "id": cid,
        "kind": kind,
        "engine": "gflow-cli",
        "output_filename": item.get("output_filename"),
        "exit_code": rc,
        "local_path": None,
        "local_paths": [],
        "media_ids": [],
        "missing_media_ids": [],
        "project": payload.get("project") or payload.get("project_id") or item.get("project"),
        "route": payload.get("route"),
        "visibility": payload.get("visibility"),
        "charged": "no",
        "next_action": None,
        "retryable": False,
        "operation_id": None,
        "docs": None,
        "error": None,
    }

    paths, media_ids, missing_ids = extract_paths_and_ids(payload)
    base["local_paths"] = paths
    base["local_path"] = paths[0] if paths else None
    base["media_ids"] = media_ids
    base["missing_media_ids"] = missing_ids

    if rc == 0 and str(payload.get("status") or "ok").lower() not in ("fail", "error", "failed"):
        base["status"] = "PARTIAL" if missing_ids else "SUCCESS"
        base["charged"] = "yes" if kind in BILLED_KINDS else "no"
        return base

    if rc == 80 or payload.get("partial") is True:
        base["status"] = "PARTIAL"
        base["charged"] = "yes" if kind in BILLED_KINDS else "no"
        base["next_action"] = "reconcile"
        base["error"] = "Partial delivery (exit 80); recover missing_media_ids without regenerating."
        return base

    err_obj = payload.get("error") if isinstance(payload.get("error"), dict) else payload
    charged = str(err_obj.get("charged") or ("maybe" if rc in (7, 9, 22, 43, 44) else "no")).lower()
    next_action = err_obj.get("next_action")
    retryable = bool(err_obj.get("retryable", False))
    detail = err_obj.get("detail") or err_obj.get("title") or stderr or stdout or f"gflow exited with {rc}"

    base["charged"] = charged
    base["next_action"] = next_action
    base["retryable"] = retryable
    base["operation_id"] = err_obj.get("operation_id")
    base["docs"] = err_obj.get("docs")
    base["error"] = str(detail)[:1000]

    if charged in ("maybe", "yes") or next_action == "reconcile":
        base["status"] = "RECONCILE_REQUIRED"
    elif next_action == "reauth" or rc in (3, 8, 12, 14, 38):
        base["status"] = "AUTH_REQUIRED"
    else:
        base["status"] = "FAILED"
    return base


def write_outputs(results: list[dict], items_by_id: dict[str, dict], result_path: Path, retry_path: Path) -> None:
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    safe_retry_items = []
    for rec in results:
        if rec.get("status") == "FAILED" and rec.get("charged") == "no":
            orig = items_by_id.get(str(rec.get("id")))
            if orig:
                safe_retry_items.append(orig)
    if safe_retry_items:
        retry_path.write_text(json.dumps(safe_retry_items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    elif retry_path.exists():
        retry_path.unlink(missing_ok=True)


def main() -> None:
    configure_stdout()
    parser = argparse.ArgumentParser(description="Bill-safe wave runner for gflow CLI")
    parser.add_argument("manifest", type=Path, help="Wave manifest JSON array")
    parser.add_argument("--out-dir", type=Path, default=Path("./outputs"), help="Output directory for generated assets")
    parser.add_argument("--result-json", type=Path, default=None, help="Path for wave_result.json (default: <out-dir>/<manifest_stem>_result.json)")
    parser.add_argument("--config", type=Path, default=None, help="Optional local config.json")
    parser.add_argument("--max-credits", type=int, default=None, help="Default credit cap per billed video item")
    parser.add_argument("--allow-uncapped-video", action="store_true", help="Allow running billed video jobs without --max-credits")
    parser.add_argument("--jitter", default=None, help="Anti-bot pause between submissions, e.g. '2-5' or '0'")
    parser.add_argument("--timeout", type=int, default=900, help="Per-item subprocess timeout in seconds (default: 900)")
    parser.add_argument("--resume", action="store_true", help="Resume from existing result JSON (skip SUCCESS & RECONCILE_REQUIRED)")
    parser.add_argument("--dry-run", action="store_true", help="Print resolved gflow commands without executing or spending credits")
    args = parser.parse_args()

    if not args.manifest.exists():
        raise SystemExit(f"ERROR: Manifest not found: {args.manifest}")

    items = json.loads(args.manifest.read_text(encoding="utf-8"))
    if not isinstance(items, list) or not items:
        raise SystemExit("ERROR: Manifest root must be a non-empty JSON array.")

    cfg = load_config(args.config)
    defaults = cfg.get("gflow") or {}
    jitter_lo, jitter_hi = parse_jitter(args.jitter if args.jitter is not None else str(defaults.get("jitter") or "2-5"))

    gflow_bin = shutil.which("gflow") or "gflow"
    if not args.dry_run and shutil.which("gflow") is None:
        raise SystemExit("ERROR: `gflow` executable not found in PATH.")

    stem = args.manifest.stem.replace("_manifest", "")
    result_path = args.result_json or (args.out_dir / f"{stem}_result.json")
    retry_path = result_path.with_name(f"{stem}_retry_manifest.json")

    items_by_id = {str(it.get("id") or f"item#{i + 1}"): it for i, it in enumerate(items)}
    prior_by_id: dict[str, dict] = {}
    if args.resume and result_path.exists():
        try:
            prev = json.loads(result_path.read_text(encoding="utf-8"))
            if isinstance(prev, list):
                prior_by_id = {str(r.get("id")): r for r in prev if isinstance(r, dict) and r.get("id")}
        except Exception as exc:
            print(f"[WARN] Could not parse prior result JSON ({exc}); starting fresh.")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    submitted_count = 0

    for idx, item in enumerate(items):
        cid = str(item.get("id") or f"item#{idx + 1}")
        prev_rec = prior_by_id.get(cid)
        if prev_rec and prev_rec.get("status") in ("SUCCESS", "RECONCILE_REQUIRED", "PARTIAL"):
            print(f"[SKIP {cid}] Prior status={prev_rec['status']} (preserved by --resume; zero duplicate spend).")
            results.append(prev_rec)
            continue

        try:
            cmd = build_gflow_command(
                gflow_bin,
                item,
                args.out_dir,
                defaults,
                args.max_credits,
                args.allow_uncapped_video,
            )
        except ValueError as exc:
            rec = {
                "id": cid,
                "kind": str(item.get("kind") or "image"),
                "engine": "gflow-cli",
                "status": "FAILED",
                "charged": "no",
                "next_action": "fix_input",
                "retryable": False,
                "error": str(exc),
            }
            print(f"[ERR  {cid}] {exc}")
            results.append(rec)
            continue

        if args.dry_run:
            print(f"[DRY-RUN {idx + 1}/{len(items)}] {cid}: {' '.join(cmd)}")
            results.append(
                {
                    "id": cid,
                    "kind": str(item.get("kind") or "image"),
                    "engine": "gflow-cli",
                    "status": "DRY_RUN",
                    "command": cmd,
                }
            )
            continue

        if submitted_count > 0 and jitter_hi > 0:
            pause = random.uniform(jitter_lo, jitter_hi)
            print(f"[JITTER] Waiting {pause:.1f}s before submitting {cid}...")
            time.sleep(pause)

        print(f"[RUN  {idx + 1}/{len(items)}] {cid} ({item.get('kind', 'image')})...", flush=True)
        submitted_count += 1
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=args.timeout,
            )
            rec = classify_result(item, proc.returncode, proc.stdout, proc.stderr)
        except subprocess.TimeoutExpired:
            rec = {
                "id": cid,
                "kind": str(item.get("kind") or "image"),
                "engine": "gflow-cli",
                "status": "RECONCILE_REQUIRED",
                "charged": "maybe",
                "next_action": "reconcile",
                "retryable": False,
                "error": f"Subprocess timed out after {args.timeout}s; DO NOT auto-resend before checking Flow.",
            }

        results.append(rec)
        write_outputs(results, items_by_id, result_path, retry_path)
        print(
            f"[{rec['status']:18s}] {cid} | charged={rec.get('charged')} | "
            f"next={rec.get('next_action')} | file={rec.get('local_path') or '-'}"
        )

        if rec["status"] == "AUTH_REQUIRED":
            print("\n[STOP] Auth expired (`reauth`). Run `gflow auth login --browser chrome`, then rerun with `--resume`.")
            break
        if rec.get("exit_code") == 10:
            print("\n[STOP] WAF rejection (exit 10). Cooling down wave; check account safety & widen `--jitter`.")
            break

    if not args.dry_run:
        write_outputs(results, items_by_id, result_path, retry_path)
        ok = sum(1 for r in results if r.get("status") == "SUCCESS")
        reconcile = sum(1 for r in results if r.get("status") in ("RECONCILE_REQUIRED", "PARTIAL"))
        failed = len(results) - ok - reconcile
        print("\n=== GFLOW WAVE SUMMARY ===")
        print(f"Succeeded: {ok}/{len(results)} | Reconcile/Partial: {reconcile} | Safe Failed: {failed}")
        print(f"Result JSON: {result_path}")
        if retry_path.exists():
            print(f"Safe Retry Manifest (charged=no only): {retry_path}")
        if reconcile > 0 or failed > 0:
            raise SystemExit(1)
    else:
        print(f"\n[DRY-RUN OK] Validated command plan for {len(results)} item(s). Zero credits spent.")


if __name__ == "__main__":
    main()
