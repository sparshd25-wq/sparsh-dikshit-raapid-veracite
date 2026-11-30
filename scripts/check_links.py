"""Fail if README.md or docs/*.md link to a local file that does not exist.   python scripts/check_links.py"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
bad = []
for md in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md")), ROOT / "prompts" / "CHANGELOG.md"]:
    for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", md.read_text(encoding="utf-8")):
        if target.startswith(("http://", "https://", "mailto:")) or target.isupper():
            continue
        if not (md.parent / target).exists() and not (ROOT / target).exists():
            bad.append(f"{md.relative_to(ROOT)} -> {target}")
print("\n".join(bad) if bad else "All local links resolve.")
sys.exit(1 if bad else 0)
