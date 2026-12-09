#!/usr/bin/env python3
"""
Pre-publish privacy/secret auditor & clean release ZIP packager for Agent Skill repos.

Before publishing your toolkit to GitHub, Bilibili, or Feishu:
  1. Scans every eligible file for leaked API keys, tokens, personal emails, or hardcoded user paths
  2. Excludes runtime artifacts (`workspace/`, `outputs/`, `config.json`, `__pycache__`, media files)
  3. Optionally builds a clean shareable ZIP (`<skill_name>-v<version>.zip`) that end users can
     unzip directly into `~/.agents/skills/`
"""

from __future__ import annotations

import argparse
import re
import sys
import zipfile
from pathlib import Path

EXCLUDE_DIRS = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    "workspace",
    "outputs",
    "final",
    "waves",
    "ego-rounds",
    "music",
    "stems",
    "_archive_prev",
    "dist",
    "release",
}
EXCLUDE_FILES = {"config.json", ".env", ".DS_Store", "Thumbs.db"}
EXCLUDE_EXTS = {
    ".pyc", ".pyo", ".zip", ".tar", ".gz",
    ".mp4", ".mov", ".mkv", ".webm", ".avi",
    ".mp3", ".wav", ".flac", ".m4a",
    ".png", ".jpg", ".jpeg", ".webp",
    ".key", ".token", ".pem",
}

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OpenAI/REST sk- key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("GitHub PAT", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("Bearer real token", re.compile(r"Bearer\s+(?!YOUR_|<|\$\{)[A-Za-z0-9._-]{24,}")),
    ("Personal Windows path", re.compile(r"[A-Za-z]:[/\\]Users[/\\](?!<|your|name|username)[A-Za-z0-9._-]{2,}[/\\]", re.IGNORECASE)),
    ("Personal macOS/Linux path", re.compile(r"/(?:Users|home)/(?!<|your|name|username)[A-Za-z0-9._-]{2,}/")),
]
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
SAFE_EMAIL_DOMAINS = {"example.com", "example.org", "users.noreply.github.com"}


def configure_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def collect_release_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if any(part in EXCLUDE_DIRS for part in rel.parts[:-1]):
            continue
        if p.name in EXCLUDE_FILES or p.name.startswith(".env."):
            continue
        if p.suffix.lower() in EXCLUDE_EXTS:
            continue
        files.append(p)
    return files


def audit_files(root: Path, files: list[Path]) -> list[str]:
    findings: list[str] = []
    for fp in files:
        rel = fp.relative_to(root).as_posix()
        try:
            text = fp.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            for label, pat in SECRET_PATTERNS:
                if pat.search(line):
                    findings.append(f"{rel}:{lineno} -> {label}: {line.strip()[:120]}")
            for m in EMAIL_RE.finditer(line):
                email = m.group(0)
                domain = email.split("@", 1)[1].lower()
                if domain not in SAFE_EMAIL_DOMAINS:
                    findings.append(f"{rel}:{lineno} -> Personal email detected: {email}")
    return findings


def main() -> None:
    configure_stdout()
    parser = argparse.ArgumentParser(description="Audit Skill repo for secrets/PII and build a clean release ZIP")
    parser.add_argument("project_dir", type=Path, nargs="?", default=Path(__file__).resolve().parent.parent, help="Skill root directory")
    parser.add_argument("--skill-name", default=None, help="Top-level folder name inside release ZIP (default: project_dir.name)")
    parser.add_argument("--out-zip", type=Path, default=None, help="Optional path to write clean release ZIP")
    parser.add_argument("--audit-only", action="store_true", help="Only run privacy/secret audit without building ZIP")
    args = parser.parse_args()

    root = args.project_dir.resolve()
    if not (root / "SKILL.md").exists():
        raise SystemExit(f"ERROR: SKILL.md not found in {root}")

    files = collect_release_files(root)
    print(f"[SCAN] Auditing {len(files)} release-eligible file(s) in {root} ...")
    findings = audit_files(root, files)

    if findings:
        print(f"\n[FAIL] Found {len(findings)} potential secret/PII issue(s):")
        for f in findings:
            print(f"  - {f}")
        raise SystemExit(1)

    print(f"[PASS] Zero leaked keys, personal emails, or hardcoded user paths across {len(files)} file(s).")
    if args.audit_only or not args.out_zip:
        for fp in files:
            print(f"  + {fp.relative_to(root).as_posix()}")
        return

    skill_name = args.skill_name or root.name
    args.out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fp in files:
            arcname = f"{skill_name}/{fp.relative_to(root).as_posix()}"
            zf.write(fp, arcname=arcname)

    print(f"\n[PACKAGED] {args.out_zip} ({args.out_zip.stat().st_size / 1024:.1f} KB, {len(files)} files)")
    print(f"End users unzip `{skill_name}/` into `~/.agents/skills/{skill_name}` (or `~/.claude/skills/` / `~/.cursor/skills/`).")


if __name__ == "__main__":
    main()
