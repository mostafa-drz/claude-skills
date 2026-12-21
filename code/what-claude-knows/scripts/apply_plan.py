#!/usr/bin/env python3
"""Apply a plan copied from the what-claude-knows page to memory FILES.

Usage:
  python3 scripts/apply_plan.py plan.txt --items items.json            dry run: what would change, changes nothing
  python3 scripts/apply_plan.py plan.txt --items items.json --yes      apply it, after backing up every file touched
  python3 scripts/apply_plan.py plan.txt --items items.json --verify   after applying: did each change land?

plan.txt is what "Copy plan for Claude" produced (the "what-claude-knows apply" line and
the fenced JSON); the bare JSON works too. items.json is the scan the review was built
from. Standard library only.

Only file-based memory is applied here: Claude Code's CLAUDE.md layers, rules, imports
and auto memory. Changes to memory reached through memory tools (claude.ai chat memory,
cloud-session notes) are listed under "use_tools" for Claude to apply with those tools.

Safety, enforced here rather than hoped for:
- the plan is checked against the scan: a change whose id, file and fingerprint aren't the
  scan's, or whose file wasn't scanned from a writable source, is refused. A forged or
  edited plan can't reach any other file;
- every change is found again by the fingerprint of the ORIGINAL text. If it isn't in the
  file any more, the memory changed after the review: skipped and reported, never guessed;
- the dry run shows the text actually found in the file (masked) and how many lines it
  spans, not the plan's description of it;
- a fix is one plain line: no line breaks, headings, @imports, code fences, comments or
  masked text, so it can't smuggle new instructions into a file Claude loads;
- --yes first copies each file into a new owner-only backup folder, then writes, keeping
  the file's line endings. A ledger records what was applied, so pasting the same plan
  again changes nothing (even where two lines are identical);
- a delete removes exactly the item's lines, a fix replaces them and keeps the bullet and its
  [stated] tag, and nothing else in the file moves.
"""
import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scan_memory import BULLET_RE, TAG_RE, bad_fix_text, clean, detect, fingerprint, split_items  # noqa: E402

FILE_SOURCES = ("user-md", "project-md", "local-md", "parent-md", "nested-md", "agents-md", "import")
MANAGED = ("/etc/claude-code", "/Library/Application Support/ClaudeCode", "C:/Program Files/ClaudeCode")


def parse_plan(text):
    m = re.search(r"```(?:json)?\s*\n(.*?)\n```", text, re.S)
    plan = json.loads(m.group(1) if m else text)
    if not isinstance(plan, dict) or plan.get("skill") != "what-claude-knows" or not isinstance(plan.get("changes"), list):
        raise ValueError("not a what-claude-knows plan (missing skill or changes)")
    return plan


def bad_after(after):
    """Why this replacement text can't be written, or None (the validator uses the same rule)."""
    why = bad_fix_text(after)
    return f"the new text {why}" if why else None


def is_managed(path):
    p = str(path).replace("\\", "/")
    return any(p.lower().startswith(m.lower()) for m in MANAGED)


def file_path(display):
    return Path(os.path.expanduser(display)) if display.startswith("~") else Path(display)


def find_all(text, fp):
    """(start_line, n_lines, raw) for every item in the file with this fingerprint."""
    _, chunks = split_items(text)
    return [(ln, raw.count("\n") + 1, raw, heading) for ln, heading, raw, _ in chunks if fingerprint(raw) == fp]


def replacement(raw, new_text, heading=""):
    """The fixed line, keeping what makes it the same kind of line: a frontmatter line keeps
    its key (and the value is quoted, so the YAML stays valid), a heading keeps its #s, a
    bullet keeps its marker and [stated] tag."""
    first = raw.split("\n", 1)[0]
    if heading == "frontmatter":
        key = re.match(r"^\s*[\w.\-]+:\s*", first)
        if key:
            return f"{key.group(0).rstrip()} {json.dumps(new_text.strip(), ensure_ascii=False)}"
    hashes = re.match(r"^\s*#{1,6}\s+", first)
    if hashes:
        return f"{hashes.group(0)}{new_text.strip()}"
    bullet = BULLET_RE.match(first)
    prefix = bullet.group(0) if bullet else re.match(r"^\s*", first).group(0)
    tag = TAG_RE.match(first[len(prefix):])
    return f"{prefix}{tag.group(0) if tag else ''}{new_text.strip()}"


def read_file(path):
    """(text with \\n, newline style) or raise ValueError with a reason."""
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("not UTF-8 text; change it by hand") from None
    nl = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n"), nl


def load_ledger(root):
    try:
        return json.loads((root / "ledger.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plan")
    ap.add_argument("--items", required=True, help="the scan (items.json) the review was built from")
    ap.add_argument("--yes", action="store_true", help="apply; without it this is a dry run")
    ap.add_argument("--verify", action="store_true", help="report whether each file change has landed; writes nothing")
    ap.add_argument("--backup-dir", default=str(Path.home() / ".claude" / "skills" / "what-claude-knows" / "backups"))
    args = ap.parse_args()
    try:
        plan = parse_plan(Path(args.plan).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"ERROR: cannot read the plan: {exc}")
        return 1
    if plan.get("surface") == "demo":
        print("This is the demo plan: nothing real to apply. Run the skill on your own memory to get a real one.")
        return 0
    try:
        scan = json.loads(Path(args.items).read_text(encoding="utf-8"))
        scanned = {it["id"]: it for it in scan["items"]}
        writable = {s["id"] for s in scan["sources"] if s.get("writable")}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"ERROR: cannot read the scan {args.items}: {exc}")
        return 1

    # Without a review name, the plan's own content names its ledger entry, so two unrelated
    # hand-made plans never share one.
    anon = "plan-" + hashlib.sha256(json.dumps(plan["changes"], sort_keys=True).encode()).hexdigest()[:12]
    review = re.sub(r"[^A-Za-z0-9-]", "", str(plan.get("review") or anon))[:40] or anon
    root = Path(args.backup_dir).expanduser()
    ledger = load_ledger(root)
    done = set(ledger.get(review, []))

    report = {"applied": [], "would_apply": [], "already_applied": [], "skipped": [], "use_tools": []}
    if args.verify:
        report = {"landed": [], "not_landed": [], "skipped": [], "use_tools": []}
    per_file, seen_ids = {}, set()
    for c in plan["changes"]:
        if not isinstance(c, dict):
            report["skipped"].append({"id": None, "why": "not a change object"})
            continue
        cid, action = c.get("id"), c.get("action")
        if cid in seen_ids:
            # The same memory twice would land on a second, identical line nobody picked.
            report["skipped"].append({"id": cid, "why": "listed twice in the plan; applied once"})
            continue
        seen_ids.add(cid)
        if action not in ("delete", "fix"):
            report["skipped"].append({"id": cid, "why": f"unknown action {action!r}"})
            continue
        if action == "fix":
            after = c.get("after") if isinstance(c.get("after"), str) else ""
            why = "fix with no new text" if not after.strip() else bad_after(after)
            if why:
                report["skipped"].append({"id": cid, "why": why})
                continue
        src = str(c.get("source", ""))
        it = scanned.get(cid)
        if not it or it.get("file") != c.get("file") or it.get("fp") != c.get("fp") or it.get("source") != src:
            report["skipped"].append({"id": cid, "why": "doesn't match the scan (id, source, file and fingerprint); not done"})
            continue
        if src not in writable or is_managed(file_path(it["file"])):
            report["skipped"].append({"id": cid, "why": f"{it['file']} is read-only here; not written"})
            continue
        if not (src in FILE_SOURCES or src.startswith(("auto:", "agent:"))):
            report["use_tools"].append(c)
            continue
        per_file.setdefault(it["file"], []).append(c)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    dest = None
    for display, changes in per_file.items():
        path = file_path(display)
        try:
            text, nl = read_file(path)
        except (OSError, ValueError) as exc:
            for c in changes:
                report["skipped"].append({"id": c["id"], "why": f"cannot read {display}: {exc}"})
            continue
        if args.verify:
            for c in changes:
                # The scan says how many copies of this line there were; a delete landed when one is gone.
                before_n = sum(1 for x in scanned.values() if x["file"] == display and x["fp"] == c["fp"])
                gone = sum(1 for x in plan["changes"] if isinstance(x, dict) and x.get("file") == display
                           and x.get("fp") == c["fp"] and x.get("id") in done)
                now_n = len(find_all(text, c["fp"]))
                ok = c["id"] in done and now_n <= before_n - gone
                if ok and c["action"] == "fix":
                    after = re.sub(r"\s+", " ", c["after"]).strip()
                    ok = after in re.sub(r"\s+", " ", text.replace('\\"', '"'))
                (report["landed"] if ok else report["not_landed"]).append({"id": c["id"], "file": display, "action": c["action"]})
            continue
        lines = text.split("\n")
        located, taken = [], set()
        for c in changes:
            if c["id"] in done:
                report["already_applied"].append({"id": c["id"], "file": display})
                continue
            hint = scanned[c["id"]].get("line") or 0
            hits = [h for h in find_all(text, c["fp"]) if h[0] not in taken]
            if not hits:
                report["skipped"].append({"id": c["id"], "why": "changed or removed since the review; re-run the review for it"})
                continue
            hit = min(hits, key=lambda h: abs(h[0] - hint))
            taken.add(hit[0])
            located.append((hit, c))
        spans = sorted((h[0], h[0] + h[1] - 1) for h, _ in located)
        if any(a[1] >= b[0] for a, b in zip(spans, spans[1:])):
            for _, c in located:
                report["skipped"].append({"id": c["id"], "why": "two changes overlap in this file; apply them one review at a time"})
            continue
        for (start, n, raw, heading), c in sorted(located, key=lambda x: -x[0][0]):
            entry = {"id": c["id"], "file": display, "line": start, "lines": n, "action": c["action"],
                     "found": detect(clean(raw)[0])[0][:300]}
            if c["action"] == "delete":
                del lines[start - 1:start - 1 + n]
                # Don't leave a double blank where a paragraph was.
                if 0 <= start - 2 and start - 1 < len(lines) and not lines[start - 2].strip() and not lines[start - 1].strip():
                    del lines[start - 1]
            else:
                lines[start - 1:start - 1 + n] = [replacement(raw, c["after"], heading)]
                entry["after"] = c["after"].strip()
            if c.get("rotate"):
                entry["rotate"] = True
            (report["applied"] if args.yes else report["would_apply"]).append(entry)
        if args.yes and located:
            if dest is None:
                root.mkdir(parents=True, exist_ok=True)
                dest = (root / f"{review}-{stamp}").resolve()
                if root.resolve() not in dest.parents:
                    print("ERROR: backup folder escaped its root; nothing written")
                    return 1
                dest.mkdir()                      # new every run: an earlier backup is never overwritten
                # The backup holds the very lines being removed (secrets included): owner-only.
                for d in (root, dest):
                    with contextlib.suppress(OSError):
                        d.chmod(0o700)
            # Readable name plus a hash of the full path: /x/a_b/CLAUDE.md and /x/a/b/CLAUDE.md differ.
            tag = hashlib.sha256(str(path).encode()).hexdigest()[:8]
            safe = re.sub(r"[^A-Za-z0-9._-]+", "_", str(path))[-140:] + "." + tag
            shutil.copy2(path, dest / safe)
            with contextlib.suppress(OSError):
                (dest / safe).chmod(0o600)
            path.write_bytes(nl.join(lines).encode("utf-8"))
            done.update(c["id"] for _, c in located)
            report["backup"] = str(dest)
    if args.yes and report["applied"]:
        ledger[review] = sorted(done)
        tmp = root / "ledger.json.tmp"
        tmp.write_text(json.dumps(ledger), encoding="utf-8")
        with contextlib.suppress(OSError):
            tmp.chmod(0o600)
        tmp.replace(root / "ledger.json")

    report["mode"] = "verify" if args.verify else "applied" if args.yes else "dry-run"
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
