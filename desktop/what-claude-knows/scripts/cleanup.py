#!/usr/bin/env python3
"""Remove this run's private work folder, and nothing else.

Usage:  python3 scripts/cleanup.py /tmp/what-claude-knows.XXXXXX

Only a folder named what-claude-knows.<6+ characters> directly inside the temp directory,
owned by this user, is removed; anything else is refused. That keeps the clean-up step from
ever becoming a general "rm -rf" the skill is allowed to run.
"""
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path


def main(argv):
    if len(argv) != 1:
        print(__doc__.strip().splitlines()[2])
        return 2
    p = Path(argv[0])
    ok_parent = {Path("/tmp").resolve(), Path(tempfile.gettempdir()).resolve()}
    try:
        rp = p.resolve(strict=True)
    except OSError:
        print(f"Nothing to remove: {p} doesn't exist.")
        return 0
    if (p.is_symlink() or rp.parent not in ok_parent or not re.fullmatch(r"what-claude-knows\.[A-Za-z0-9]{6,}", rp.name)
            or not rp.is_dir() or (hasattr(os, "getuid") and rp.stat().st_uid != os.getuid())):
        print(f"Refused: {p} isn't this run's work folder.")
        return 1
    shutil.rmtree(rp)
    print(f"Removed {rp}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
