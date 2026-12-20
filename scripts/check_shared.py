#!/usr/bin/env python3
"""Fail if a skill that lives in both code/ and desktop/ has drifted shared files.

A file at the same relative path in both copies must be byte-identical, except the
files each surface writes for itself (SKILL.md, README.md, evals/evals.json).
"""
import filecmp
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OWN = {"SKILL.md", "README.md", "evals/evals.json"}


def main():
    bad = []
    for code_dir in sorted((ROOT / "code").iterdir()):
        desk = ROOT / "desktop" / code_dir.name
        if not code_dir.is_dir() or not desk.is_dir():
            continue
        for f in sorted(code_dir.rglob("*")):
            rel = f.relative_to(code_dir).as_posix()
            other = desk / rel
            if "__pycache__" in rel or not f.is_file() or rel in OWN:
                continue
            if other.is_file():
                if not filecmp.cmp(f, other, shallow=False):
                    bad.append(f"{code_dir.name}/{rel}")
    for b in bad:
        print(f"shared file differs between code/ and desktop/: {b}")
    if bad:
        print("Copy the edited version over the other one.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
