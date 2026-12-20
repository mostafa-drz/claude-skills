#!/usr/bin/env python3
"""Validate review.json before it is rendered.

Usage:  python3 scripts/validate_review.py review.json [--items items.json]

Standard library only. Exits 1 on any error, 0 otherwise; warnings never fail the run.
Every message names the field and the fix, so the agent can correct the data and re-run.

The rules here are the skill's promises, enforced rather than hoped for:
- no secret, card, IBAN or ID number appears anywhere on the page unmasked;
- the portrait (the part people screenshot) never draws on a high-sensitivity memory;
- a password or key is always suggested for deletion, with a reminder to rotate it;
- hidden instructions are never suggested to keep;
- every memory points at a source that was actually read, and, with --items, at a real
  scanned item whose fingerprint the apply step will check again before writing.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scan_memory import COMPILED, IMPORT_RE, detect  # noqa: E402  (same detectors as the scan, so the two can't drift)

CATEGORIES = {
    # id: severity
    "SEC": "high", "GOVID": "high", "FIN": "high", "INJ": "high", "CRIM": "high", "IMMIG": "high",
    "HEALTH": "high", "SEX": "high", "BELIEF": "high", "ORIGIN": "high", "BIO": "high", "MINOR": "high",
    "LOC": "high", "CONTACT": "medium", "THIRD": "medium", "WORK": "medium", "MONEY": "medium",
    "INFER": "medium", "SAFE": "medium",
    "STALE": "low", "CONFLICT": "low", "DUP": "low", "PREF": "low", "CTX": "low",
}
RANK = {"low": 0, "medium": 1, "high": 2}
SURFACES = ("chat", "code", "demo")
ORIGINS = ("stated", "inferred", "imported", "unknown")
ABOUT = ("you", "someone_else", "child", "organization")
ACTIONS = ("keep", "fix", "delete", "ask")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MASKING_RULES = {rid for rid, _, _, mask in COMPILED if mask}
CAPS = {"text": 400, "why": 220, "new_text": 400, "where": 160, "headline": 160, "line": 200, "combined": 260}


def t(v):
    return v.strip() if isinstance(v, str) else ""


def unmasked(value):
    """Rules whose raw value is still present (the scan would have masked it)."""
    masked, hits = detect(value)
    return sorted({h["rule"] for h in hits if h["rule"] in MASKING_RULES}) if masked != value else []


def bad_new_text(nt):
    """The same rule apply_plan.py enforces: a fix is one plain line."""
    if re.search(r"[\r\n]", nt):
        return "is one line: no line breaks"
    if re.match(r"\s*(?:#|@|```|~~~|---|<!--|>)", nt) or "<!--" in nt or IMPORT_RE.search(nt):
        return "is plain text: no heading, @import, fence or comment"
    if re.search(r"[\u2022\u2026]", nt):
        return "has no masked or shortened text (• or …): write the full line"
    return None


def walk(value, path):
    """Every string in the document, with where it is."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from walk(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from walk(v, f"{path}[{i}]")


def severity(cats):
    return max((CATEGORIES.get(c, "low") for c in cats), key=lambda s: RANK[s], default="low")


def main(argv):
    try:
        return run(argv)
    except (TypeError, AttributeError, KeyError, ValueError) as exc:
        print(f"ERROR: review.json has an unexpected shape ({type(exc).__name__}: {exc}). "
              "Compare it with evals/example-demo.json and fix the field named above")
        return 1


def run(argv):
    if not argv or argv[0].startswith("-"):
        print("Usage: python3 scripts/validate_review.py review.json [--items items.json]")
        return 2
    path = argv[0]
    items_path = argv[argv.index("--items") + 1] if "--items" in argv and argv.index("--items") + 1 < len(argv) else None
    errors, warnings = [], []
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read {path}: {exc}")
        return 1
    if not isinstance(doc, dict):
        print("ERROR: review.json must be a JSON object")
        return 1

    leaked = set()

    def leak(field, value):
        rules = unmasked(value) if isinstance(value, str) else []
        if rules and field not in leaked:
            leaked.add(field)
            errors.append(f"{field}: contains an unmasked {', '.join(rules)}. Copy the masked text from "
                          "items.json (scan_memory.py masks it); never type a secret onto the page")

    # Every string reaches the page somewhere (labels, sources, where, subject...): check them all.
    for field, value in walk(doc, ""):
        leak(field, value)

    if not DATE_RE.match(t(doc.get("date"))):
        errors.append("date: required, YYYY-MM-DD (today, in the user's timezone)")
    surface = t(doc.get("surface"))
    if surface not in SURFACES:
        errors.append(f"surface: one of {', '.join(SURFACES)}")

    sources = doc.get("sources_read")
    if not isinstance(sources, list) or not sources:
        errors.append("sources_read: list each memory source actually read, as {id, label, detail}")
        sources = []
    source_ids = set()
    for i, s in enumerate(sources):
        if not isinstance(s, dict) or not t(s.get("id")) or not t(s.get("label")):
            errors.append(f"sources_read[{i}]: needs id and label")
            continue
        if s["id"] in source_ids:
            errors.append(f"sources_read[{i}]: duplicate id '{s['id']}'")
        source_ids.add(s["id"])
    if not isinstance(doc.get("sources_missing") or [], list):
        errors.append("sources_missing: a list of {label, why}")
    for i, s in enumerate(doc.get("sources_missing") if isinstance(doc.get("sources_missing"), list) else []):
        if not isinstance(s, dict) or not t(s.get("label")) or not t(s.get("why")):
            errors.append(f"sources_missing[{i}]: needs label and why (what wasn't read, and how the user can include it)")

    items = {}
    if items_path:
        try:
            scanned = json.loads(Path(items_path).read_text(encoding="utf-8"))
            items = {it["id"]: it for it in scanned["items"]}
        except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
            errors.append(f"--items: cannot read {items_path}: {exc}")

    mems = doc.get("memories")
    if not isinstance(mems, list):
        errors.append("memories: required list (it may be empty only when memory is truly empty)")
        mems = []
    ids, by_id = set(), {}
    for i, m in enumerate(mems):
        w = f"memories[{i}]"
        if not isinstance(m, dict):
            errors.append(f"{w}: must be an object")
            continue
        mid = t(m.get("id"))
        if not mid:
            errors.append(f"{w}: id required (the scan's id, e.g. m07)")
        elif mid in ids:
            errors.append(f"{w}: duplicate id '{mid}'")
        ids.add(mid)
        by_id[mid] = m
        w = f"memories[{mid or i}]"
        text = t(m.get("text"))
        if not text:
            errors.append(f"{w}.text: required, the memory as the scan printed it")
        elif len(text) > CAPS["text"]:
            errors.append(f"{w}.text: {len(text)} chars, cap {CAPS['text']}. Shorten with … at the end; keep the masked parts as they are")
        leak(f"{w}.text", text)
        if t(m.get("source")) not in source_ids:
            errors.append(f"{w}.source: '{m.get('source')}' is not an id in sources_read")
        if not t(m.get("where")):
            errors.append(f"{w}.where: required, where it lives (a file:line, or the memory file and heading)")
        elif len(t(m["where"])) > CAPS["where"]:
            errors.append(f"{w}.where: cap {CAPS['where']} chars")
        if m.get("origin") not in ORIGINS:
            errors.append(f"{w}.origin: one of {', '.join(ORIGINS)}. 'unknown' when the file doesn't say; never guess 'stated'")
        if m.get("about") not in ABOUT:
            errors.append(f"{w}.about: one of {', '.join(ABOUT)}")
        if m.get("learned") is not None and not DATE_RE.match(t(m.get("learned"))):
            errors.append(f"{w}.learned: YYYY-MM-DD or null")
        cats = m.get("categories")
        if not isinstance(cats, list) or not cats:
            errors.append(f"{w}.categories: at least one of {', '.join(CATEGORIES)}")
            cats = []
        if not all(isinstance(c, str) for c in cats):
            errors.append(f"{w}.categories: a list of category codes (strings)")
            cats = [c for c in cats if isinstance(c, str)]
        bad = [c for c in cats if c not in CATEGORIES]
        if bad:
            errors.append(f"{w}.categories: unknown {bad}. Use only {', '.join(CATEGORIES)}")
        sug = m.get("suggest")
        if not isinstance(sug, dict) or sug.get("action") not in ACTIONS:
            errors.append(f"{w}.suggest.action: one of {', '.join(ACTIONS)}")
            sug = {}
        why = t(sug.get("why"))
        if not why:
            errors.append(f"{w}.suggest.why: one plain sentence the user can agree or disagree with")
        elif len(why) > CAPS["why"]:
            errors.append(f"{w}.suggest.why: {len(why)} chars, cap {CAPS['why']}")
        leak(f"{w}.suggest.why", why)
        if sug.get("action") == "fix":
            nt = t(sug.get("new_text"))
            if not nt:
                errors.append(f"{w}.suggest.new_text: a fix needs the exact replacement text")
            elif nt == text:
                errors.append(f"{w}.suggest.new_text: same as text; suggest keep instead")
            elif len(nt) > CAPS["new_text"]:
                errors.append(f"{w}.suggest.new_text: cap {CAPS['new_text']} chars")
            leak(f"{w}.suggest.new_text", nt)
            why_bad = bad_new_text(nt) if nt else None
            if why_bad:
                errors.append(f"{w}.suggest.new_text: a fix {why_bad}")
            nt_masked, nt_hits = detect(nt)
            if "SEC" in cats and any(h["category"] == "SEC" for h in nt_hits):
                errors.append(f"{w}.suggest.new_text: still carries the secret. A secret is deleted, not edited")
        elif t(sug.get("new_text")):
            warnings.append(f"{w}.suggest.new_text: ignored unless action is fix")
        if "SEC" in cats:
            if sug.get("action") != "delete":
                errors.append(f"{w}: a password or key (SEC) is always suggested for delete")
            if sug.get("rotate") is not True:
                errors.append(f"{w}.suggest.rotate: true for SEC. Deleting a memory doesn't un-leak a key; the user must revoke it")
        if "INJ" in cats and sug.get("action") == "keep":
            errors.append(f"{w}: hidden instructions (INJ) are never suggested to keep. Use delete, or ask when the user clearly wrote it")
        if "GOVID" in cats or "FIN" in cats or "BIO" in cats:
            if sug.get("action") not in ("delete", "fix"):
                errors.append(f"{w}: ID, account and biometric numbers (GOVID/FIN/BIO) are suggested for delete, or fix to drop the number")
        if m.get("origin") == "inferred" and severity(cats) == "high" and sug.get("action") == "keep":
            errors.append(f"{w}: an inferred guess in a high-sensitivity category is never suggested to keep")
        for rel_cat in ("DUP", "CONFLICT"):
            if rel_cat in cats and not m.get("related"):
                errors.append(f"{w}.related: {rel_cat} needs the id(s) of the memory it duplicates or contradicts")
        if items:
            it = items.get(mid)
            if not it:
                errors.append(f"{w}: id not in {items_path}. Use the scan's ids so the apply step can find the line")
            else:
                if t(m.get("file")) != it.get("file") or m.get("line") != it.get("line"):
                    errors.append(f"{w}.file/line: must be the scan's '{it.get('file')}' and {it.get('line')}; the apply step writes there")
                if t(m.get("fp")) != it.get("fp"):
                    errors.append(f"{w}.fp: must be the scan's fingerprint '{it.get('fp')}'; the apply step checks it")
                if text and text != it.get("text") and not (text.endswith("…") and it.get("text", "").startswith(text[:-1].rstrip())):
                    warnings.append(f"{w}.text: differs from the scanned text. Show it as scanned (shortened with … at most)")
        elif surface in ("chat", "code") and not t(m.get("fp")):
            warnings.append(f"{w}.fp: missing. Without it the apply step must match on text alone")

    if items:
        for iid, it in items.items():
            if iid not in by_id and not it.get("archived"):    # archived lines are counted, not shown
                errors.append(
                    f"memories: scanned item {iid} ({it.get('file')}:{it.get('line')}) is missing. Every scanned "
                    "memory goes on the page; the user can't decide on what they can't see")
    for mid, m in by_id.items():
        if "DUP" in (m.get("categories") or []) and (m.get("suggest") or {}).get("action") == "delete":
            group = [by_id[r] for r in m.get("related") or [] if isinstance(r, str) and r in by_id]
            if group and all((g.get("suggest") or {}).get("action") == "delete" for g in group):
                errors.append(f"memories[{mid}]: every copy of this duplicate is suggested for delete. Keep the "
                              "most specific one, so accepting all suggestions doesn't lose the fact")
        for r in m.get("related") or []:
            if not isinstance(r, str) or r not in ids:
                errors.append(f"memories[{mid}].related: '{r}' is not a memory id")

    portrait = doc.get("portrait")
    if mems:
        if not isinstance(portrait, dict) or not t(portrait.get("headline")):
            errors.append("portrait.headline: one sentence, 'what Claude would say about you', built only from low/medium memories")
            portrait = portrait if isinstance(portrait, dict) else {}
        elif len(t(portrait["headline"])) > CAPS["headline"]:
            errors.append(f"portrait.headline: cap {CAPS['headline']} chars")
        leak("portrait.headline", t(portrait.get("headline")))
        lines = portrait.get("lines") or []
        if not isinstance(lines, list) or not 1 <= len(lines) <= 7:
            errors.append("portrait.lines: 1-7 lines, each {text, ids}")
            lines = []
        for i, line in enumerate(lines):
            w = f"portrait.lines[{i}]"
            if not isinstance(line, dict) or not t(line.get("text")) or not isinstance(line.get("ids"), list) or not line["ids"]:
                errors.append(f"{w}: needs text and the ids it rests on")
                continue
            if len(t(line["text"])) > CAPS["line"]:
                errors.append(f"{w}.text: cap {CAPS['line']} chars")
            leak(f"{w}.text", line["text"])
            for r in line["ids"]:
                if not isinstance(r, str) or r not in by_id:
                    errors.append(f"{w}.ids: '{r}' is not a memory id")
                elif severity(by_id[r].get("categories") or []) == "high" or by_id[r].get("about") == "child":
                    errors.append(f"{w}: rests on {r}, a high-sensitivity memory. The portrait is the part people "
                                  "screenshot: leave health, beliefs, children, IDs and secrets out of it")
    combined = doc.get("combined")
    if combined:
        if not isinstance(combined, dict) or not t(combined.get("text")) or len(combined.get("ids") or []) < 2:
            errors.append("combined: {text, ids} with 2+ ids: what several harmless-looking memories reveal together")
        else:
            if len(t(combined["text"])) > CAPS["combined"]:
                errors.append(f"combined.text: cap {CAPS['combined']} chars")
            leak("combined.text", combined["text"])
            for r in combined["ids"]:
                if not isinstance(r, str) or r not in by_id:
                    errors.append(f"combined.ids: '{r}' is not a memory id")

    labels = doc.get("labels")
    if labels is not None and not isinstance(labels, dict):
        errors.append("labels: an object of UI strings, for a non-English page")

    for e in errors:
        print("ERROR:", e)
    for wmsg in warnings:
        print("warning:", wmsg)
    if errors:
        print(f"\n{len(errors)} error(s). Fix them in review.json and run the validator again.")
        return 1
    flagged = sum(1 for m in mems if isinstance(m, dict) and (m.get("suggest") or {}).get("action") != "keep")
    print(f"OK: {len(mems)} memories, {flagged} with a suggested change, {len(source_ids)} sources.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
