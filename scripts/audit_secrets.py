"""Fail if tracked files contain secret material or an unapproved env file."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED_ENV_FILE = ".env.example"
SECRET_PATTERNS = (
    re.compile(r"\bdapi[a-zA-Z0-9]{20,}\b"),
    re.compile(
        r"(?im)^[ \t]*(?:DATABRICKS_TOKEN|AIRFLOW__CORE__FERNET_KEY|BPS_API_KEY)[ \t]*=[ \t]*(?!$|change_me[^\r\n]*$|<[^>]+>$)[^\r\n]+$"
    ),
    re.compile(r"(?i)mongodb(?:\+srv)?://[^\s/:]+:[^\s@]+@"),
)


def tracked_files() -> list[Path]:
    result = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True)
    return [ROOT / item.decode("utf-8") for item in result.stdout.split(b"\0") if item]


def main() -> int:
    try:
        files = tracked_files()
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"SECRET AUDIT: FAIL — unable to list tracked files: {exc}", file=sys.stderr)
        return 1

    failures: list[str] = []
    env_files = [
        path.relative_to(ROOT).as_posix() for path in files if path.name.startswith(".env")
    ]
    if env_files != [ALLOWED_ENV_FILE]:
        failures.append(f"tracked environment files must be only {ALLOWED_ENV_FILE}: {env_files}")

    for path in files:
        if path.suffix in {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".lock"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for pattern in SECRET_PATTERNS:
            if pattern.search(text):
                failures.append(f"credential-like value in {path.relative_to(ROOT)}")
                break

    if failures:
        print("SECRET AUDIT: FAIL", file=sys.stderr)
        print("\n".join(f"- {failure}" for failure in failures), file=sys.stderr)
        return 1
    print("SECRET AUDIT: PASS (.env.example is the only tracked environment file)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
