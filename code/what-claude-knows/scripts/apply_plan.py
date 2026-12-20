#!/usr/bin/env python3
"""Apply a plan copied from the what-claude-knows page to memory FILES.

Usage:
  python3 scripts/apply_plan.py plan.txt [--project DIR]            dry run: print the exact diff, change nothing
  python3 scripts/apply_plan.py plan.txt [--project DIR] --yes      apply it, after backing up every file touched
  python3 scripts/apply_plan.py plan.txt [--project DIR] --verify   after applying: did each change land, per file?

plan.txt is what "Copy plan for Claude" produced (the "what-claude-knows apply" line and
the fenced JSON); the bare JSON works too. Standard library only.

Only file-based memory is applied here: Claude Code's CLAUDE.md layers, rules and auto
memory, and an unzipped export folder given with --root. Changes to memory reached through
memory tools (claude.ai chat memory, cloud-session notes) are listed under "use_tools" for
Claude to apply with those tools, never written to a file.

Safety, enforced here rather than hoped for:
- every change is found again by the fingerprint the scan took of the ORIGINAL text. If no
  item in that file has it any more, the memory changed after the review: it is skipped and
  reported, never guessed at;
- only files inside ~/.claude, the --project folder or the --root folder are written. The
  organization's managed CLAUDE.md never is;
- a dry run is the default; --yes first copies each file into the backup folder, then writes;
- a delete removes exactly the item's lines, a fix replaces them and keeps the bullet and its
  [stated] tag, and nothing else in the file moves.
"""
import argparse
import contextlib
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scan_memory import BULLET_RE, TAG_RE, detect, fingerprint, split_items  # noqa: E402

FILE_SOURCES = ("user-md", "project-md", "local-md", "dir")


def parse_plan(text):
    m = re.search(r"```(?:json)?\s*\n(.*?)\n```", text, re.S)
    body = m.group(1) if m else text
    plan = json.loads(body)
    if plan.get("skill") != "what-claude-knows" or not isinstance(plan.get("changes"), list):
        raise ValueError("not a what-claude-knows plan (missing skill or changes)")
    return plan


def resolve(display, project, root):
    if display.startswith("~"):
        return Path(os.path.expanduser(display))
    p = Path(display)
    if root and not p.is_absolute():
        return Path(root) / display.lstrip("/")
    if root and display.startswith("/") and not p.exists():
        return Path(root) / display.lstrip("/")
    if project and not p.is_absolute():
        return Path(project) / p
    return p


def allowed(path, project, root):
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser().resolve()
    roots = [home] + [Path(x).expanduser().resolve() for x in (project, root) if x]
    try:
        rp = path.resolve()
    except OSError:
        return False
    if str(rp).startswith(("/etc/claude-code", "/Library/Application Support/ClaudeCode")):
        return False
    return any(rp == r or r in rp.parents for r in roots)


def find(lines_text, fp, hint_line):
    """Return (start_line, n_lines, raw) of the item with this fingerprint, nearest the hint."""
    _, chunks = split_items(lines_text)
    hits = [(ln, raw) for ln, _, raw, _ in chunks if fingerprint(raw) == fp]
    if not hits:
        return None
    ln, raw = min(hits, key=lambda h: abs(h[0] - (hint_line or h[0])))
    return ln, raw.count("\n") + 1, raw


def landed(text, c):
    """True when this change is already reflected in the file's text (per file, never global:
    the same line can legitimately live in another file)."""
    _, chunks = split_items(text)
    fps = {fingerprint(raw) for _, _, raw, _ in chunks}
    if c["fp"] in fps:
        return False
    if c["action"] == "delete":
        return True
    after = re.sub(r"\s+", " ", c["after"]).strip()
    return any(after in re.sub(r"\s+", " ", raw) for _, _, raw, _ in chunks)


def replacement(raw, new_text):
    first = raw.split("\n", 1)[0]
    bullet = BULLET_RE.match(first)
    prefix = bullet.group(0) if bullet else ""
    rest = first[len(prefix):]
    tag = TAG_RE.match(rest)
    tag_txt = tag.group(0) if tag else ""
    indent = re.match(r"^\s*", first).group(0) if not bullet else ""
    return f"{indent}{prefix}{tag_txt}{new_text.strip()}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plan")
    ap.add_argument("--project", help="the project folder whose CLAUDE.md files the review included")
    ap.add_argument("--root", help="the folder an export was unzipped into (for --dir scans)")
    ap.add_argument("--yes", action="store_true", help="apply; without it this is a dry run")
    ap.add_argument("--verify", action="store_true", help="report whether each file change has landed; writes nothing")
    ap.add_argument("--backup-dir", default=str(Path.home() / ".claude" / "skills" / "what-claude-knows" / "backups"))
    args = ap.parse_args()
    try:
        plan = parse_plan(Path(args.plan).read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read the plan: {exc}")
        return 1
    if plan.get("surface") == "demo":
        print("This is the demo plan: nothing real to apply. Run the skill on your own memory to get a real one.")
        return 0

    report = {"applied": [], "would_apply": [], "already_applied": [], "skipped": [], "use_tools": []}
    if args.verify:
        report = {"landed": [], "not_landed": [], "use_tools": []}
    per_file = {}
    for c in plan["changes"]:
        cid, action = c.get("id"), c.get("action")
        if action not in ("delete", "fix"):
            report["skipped"].append({"id": cid, "why": f"unknown action {action!r}"})
            continue
        if action == "fix":
            after = (c.get("after") or "").strip()
            if not after:
                report["skipped"].append({"id": cid, "why": "fix with no new text"})
                continue
            masked, _ = detect(after)
            if masked != after:
                report["skipped"].append({"id": cid, "why": "the new text contains a secret or account number"})
                continue
        src = c.get("source", "")
        is_file = src in FILE_SOURCES or src.startswith("auto:")
        if not is_file or not c.get("file"):
            report["use_tools"].append(c)
            continue
        if not c.get("fp"):
            report["skipped"].append({"id": cid, "why": "no fingerprint, so the line can't be confirmed; re-run the review"})
            continue
        path = resolve(c["file"], args.project, args.root)
        if not allowed(path, args.project, args.root):
            report["skipped"].append({"id": cid, "why": f"{c['file']} is outside ~/.claude and the project; not written"})
            continue
        per_file.setdefault(path, []).append(c)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for path, changes in per_file.items():
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            for c in changes:
                report["skipped"].append({"id": c["id"], "why": f"cannot read {c['file']}: {exc}"})
            continue
        if args.verify:
            for c in changes:
                (report["landed"] if landed(text, c) else report["not_landed"]).append(
                    {"id": c["id"], "file": c["file"], "action": c["action"]})
            continue
        lines = text.split("\n")
        located = []
        for c in changes:
            hit = find(text, c["fp"], c.get("line"))
            if not hit:
                if landed(text, c):
                    report["already_applied"].append({"id": c["id"], "file": c["file"]})
                else:
                    report["skipped"].append({"id": c["id"], "why": "changed or removed since the review; re-run the review for it"})
                continue
            located.append((hit, c))
        spans = sorted(((h[0], h[0] + h[1] - 1) for h, _ in located))
        if any(a[1] >= b[0] for a, b in zip(spans, spans[1:])):
            for _, c in located:
                report["skipped"].append({"id": c["id"], "why": "two changes overlap in this file; apply them one review at a time"})
            continue
        for (start, n, raw), c in sorted(located, key=lambda x: -x[0][0]):
            entry = {"id": c["id"], "file": c["file"], "line": start, "action": c["action"], "before": c.get("before")}
            if c["action"] == "delete":
                del lines[start - 1:start - 1 + n]
                # Don't leave a double blank where a paragraph was.
                if start - 1 < len(lines) and start - 2 >= 0 and lines[start - 2].strip() == "" and lines[start - 1].strip() == "":
                    del lines[start - 1]
            else:
                new_line = replacement(raw, c["after"])
                lines[start - 1:start - 1 + n] = [new_line]
                entry["after"] = c["after"]
            if c.get("rotate"):
                entry["rotate"] = True
            (report["applied"] if args.yes else report["would_apply"]).append(entry)
        if args.yes and located and not args.verify:
            dest = Path(args.backup_dir).expanduser() / f"{plan.get('review', 'plan')}-{stamp}"
            dest.mkdir(parents=True, exist_ok=True)
            # The backup holds the very lines being removed (secrets included): owner-only.
            for d in [dest] + list(dest.parents):
                if d == Path(args.backup_dir).expanduser().parent:
                    break
                with contextlib.suppress(OSError):
                    d.chmod(0o700)
            safe = re.sub(r"[^A-Za-z0-9._-]+", "_", str(path))[-150:]
            shutil.copy2(path, dest / safe)
            with contextlib.suppress(OSError):
                (dest / safe).chmod(0o600)
            path.write_text("\n".join(lines), encoding="utf-8")
            report["backup"] = str(dest)

    report["mode"] = "verify" if args.verify else "applied" if args.yes else "dry-run"
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
