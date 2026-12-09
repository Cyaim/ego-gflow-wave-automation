#!/usr/bin/env python3
"""
Zero-spend environment preflight checker for ego-gflow-wave-automation.

Checks:
  - Python version & Pillow installation
  - ffmpeg / ffprobe availability in PATH
  - gflow CLI availability (+ optional read-only models list & auth status)
  - ego-browser (ego-lite) CLI availability
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def resolve_ego_browser() -> tuple[str | None, bool]:
    on_path = shutil.which("ego-browser")
    if on_path:
        return on_path, True
    home = Path.home()
    candidates = [
        home / ".local" / "share" / "ego" / "active_version_dir" / "ego-browser.exe",
        home / ".local" / "share" / "ego" / "active_version_dir" / "ego-browser",
    ]
    local_app = Path(os.environ.get("LOCALAPPDATA", "")) / "Citro Labs" / "ego lite" / "Application"
    if local_app.exists():
        candidates.extend(sorted(local_app.glob("*/ego-browser.exe"), reverse=True))
    for root_env in ("ProgramFiles", "ProgramFiles(x86)"):
        root_val = os.environ.get(root_env)
        if root_val:
            app_dir = Path(root_val) / "Citro Labs" / "ego lite" / "Application"
            if app_dir.exists():
                candidates.extend(sorted(app_dir.glob("*/ego-browser.exe"), reverse=True))
    for cand in candidates:
        if cand.is_file():
            return str(cand.resolve()), False
    return None, False


def configure_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def run_capture(cmd: list[str], timeout: int = 30) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except subprocess.TimeoutExpired:
        return -1, "", f"Timed out after {timeout}s"
    except Exception as exc:
        return -1, "", str(exc)


def main() -> None:
    configure_stdout()
    parser = argparse.ArgumentParser(
        description="Zero-spend environment check for ego(lite) + gflow wave automation"
    )
    parser.add_argument(
        "--check-gflow-auth",
        action="store_true",
        help="Run credit-free `gflow auth status --json` probe (may take up to 2 min on slow network)",
    )
    parser.add_argument(
        "--check-models",
        action="store_true",
        help="Run credit-free `gflow models list --json` and summarize active vs retiring models",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON summary",
    )
    args = parser.parse_args()

    pillow_ok = importlib.util.find_spec("PIL") is not None
    numpy_ok = importlib.util.find_spec("numpy") is not None
    requests_ok = importlib.util.find_spec("requests") is not None
    ego_path, ego_on_path = resolve_ego_browser()
    tools = {
        "python": sys.executable,
        "gflow": shutil.which("gflow"),
        "ego-browser": ego_path,
        "ffmpeg": shutil.which("ffmpeg"),
        "ffprobe": shutil.which("ffprobe"),
    }

    report: dict = {
        "python_version": sys.version.split()[0],
        "pillow_installed": pillow_ok,
        "numpy_installed": numpy_ok,
        "requests_installed": requests_ok,
        "tools": tools,
        "ego_on_path": ego_on_path,
        "gflow_version": None,
        "gflow_models": None,
        "gflow_auth": None,
        "warnings": [],
    }

    if tools["gflow"]:
        rc, out, err = run_capture([tools["gflow"], "--version"], timeout=15)
        report["gflow_version"] = out or err if rc == 0 else f"error(rc={rc}): {err or out}"
    else:
        report["warnings"].append("gflow CLI not found in PATH.")

    if not tools["ego-browser"]:
        report["warnings"].append(
            "ego-browser (ego-lite) not found in PATH. Install from https://lite.ego.app/ "
            "and finish first-run onboarding to register `ego-browser`."
        )
    elif not ego_on_path:
        report["warnings"].append(
            f"ego-browser found at `{tools['ego-browser']}`, but not yet on current terminal PATH "
            "(open a new terminal after onboarding, or scripts will auto-resolve this full path)."
        )

    if not tools["ffmpeg"] or not tools["ffprobe"]:
        report["warnings"].append(
            "ffmpeg/ffprobe missing in PATH (required for video QC). "
            "Windows: winget install Gyan.FFmpeg | macOS: brew install ffmpeg"
        )

    if not pillow_ok or not numpy_ok or not requests_ok:
        missing_py = [m for m, ok in (("Pillow", pillow_ok), ("numpy", numpy_ok), ("requests", requests_ok)) if not ok]
        report["warnings"].append(f"Python package(s) missing ({', '.join(missing_py)}). Run: pip install -r requirements.txt")

    if args.check_models and tools["gflow"]:
        rc, out, err = run_capture([tools["gflow"], "models", "list", "--json"], timeout=30)
        if rc == 0 and out:
            try:
                data = json.loads(out)
                img_models = [
                    {"name": m.get("name"), "aliases": m.get("aliases"), "ref_cap": m.get("ref_cap")}
                    for m in (data.get("image") or {}).get("models", [])
                ]
                vid_models = [
                    {
                        "name": m.get("name"),
                        "aliases": m.get("aliases"),
                        "ref_cap": m.get("ref_cap"),
                        "max_duration": m.get("max_duration"),
                        "retires_on": m.get("retires_on"),
                    }
                    for m in (data.get("video") or {}).get("models", [])
                ]
                report["gflow_models"] = {"image": img_models, "video": vid_models}
            except json.JSONDecodeError as exc:
                report["warnings"].append(f"Failed parsing gflow models JSON: {exc}")
        else:
            report["warnings"].append(f"gflow models list failed (rc={rc}): {err or out}")

    if args.check_gflow_auth and tools["gflow"]:
        rc, out, err = run_capture([tools["gflow"], "auth", "status", "--json"], timeout=120)
        try:
            report["gflow_auth"] = json.loads(out) if out else {"rc": rc, "stderr": err}
        except json.JSONDecodeError:
            report["gflow_auth"] = {"rc": rc, "stdout": out, "stderr": err}
        if rc != 0:
            report["warnings"].append(
                "gflow auth probe was not authenticated; run `gflow auth login --browser chrome`."
            )

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    print("=== ego(lite) + gflow Environment Preflight ===")
    print(f"Python      : {report['python_version']} ({tools['python']})")
    print(f"Python pkgs : Pillow={'OK' if pillow_ok else 'MISSING'} | numpy={'OK' if numpy_ok else 'MISSING'} | requests={'OK' if requests_ok else 'MISSING'}")
    print(f"ffmpeg      : {tools['ffmpeg'] or 'MISSING'}")
    print(f"ffprobe     : {tools['ffprobe'] or 'MISSING'}")
    print(f"gflow CLI   : {tools['gflow'] or 'MISSING'} ({report['gflow_version'] or '-'})")
    print(f"ego-browser : {tools['ego-browser'] or 'MISSING'}")

    if report["gflow_models"]:
        print("\nActive gflow Image Models:")
        for m in report["gflow_models"]["image"]:
            print(f"  - {m['name']} aliases={m['aliases']} ref_cap={m['ref_cap']}")
        print("gflow Video Models:")
        for m in report["gflow_models"]["video"]:
            status = f"RETIRES {m['retires_on']}" if m["retires_on"] else "ACTIVE"
            print(
                f"  - {m['name']} aliases={m['aliases']} ref_cap={m['ref_cap']} "
                f"max_dur={m['max_duration']}s [{status}]"
            )

    if report["gflow_auth"] is not None:
        print("\ngflow Auth Probe:")
        print(json.dumps(report["gflow_auth"], ensure_ascii=False, indent=2))

    if report["warnings"]:
        print("\nWarnings / Next Steps:")
        for w in report["warnings"]:
            print(f"  [!] {w}")
    else:
        print("\n[OK] All core tools are ready.")


if __name__ == "__main__":
    main()
