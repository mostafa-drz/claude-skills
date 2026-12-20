#!/usr/bin/env python3
"""Turn memory files into a list of reviewable items, with secrets masked.

Usage:
  python3 scripts/scan_memory.py --claude-code [--project DIR]   scan this machine's Claude Code memory
  python3 scripts/scan_memory.py --dir PATH [--label NAME]        scan a folder of .md files (an unzipped export)
  python3 scripts/scan_memory.py --zip PATH                       scan a memory export .zip without unpacking it
  python3 scripts/scan_memory.py --stdin                          scan {"label": ..., "files": {path: text}} JSON on stdin

Modes combine in one run (e.g. --claude-code --stdin), so every item gets a unique id.
Add --out items.json to write the result (default: print to stdout).

Standard library only. It never writes to the files it reads, and --stdin exists so text
read through memory tools can be scanned without a copy ever touching disk.

Each item is one memory: a bullet or a paragraph of a Markdown file (frontmatter and
headings are context, not items). For each it records where it lives (file + line), the
heading above it, its date, its [stated]/[inferred] tag, and a fingerprint of the
ORIGINAL text, so the apply step can find the exact line again after the user decides,
and refuse to touch it if it changed in between. The text it outputs is MASKED: a secret
or account number never leaves this script in full, so it never reaches the page, the
plan, or the conversation.
"""
import argparse
import hashlib
import io
import json
import os
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------- detectors
# A match is strong evidence, never a verdict: the classify step decides. Rules marked
# mask=True are replaced in the output text, the rest only add a hint.
_FOR = r"(?:\s+(?:for|to|of|on)\s+(?:the\s+|my\s+|our\s+)?[\w.\-]+(?:\s+[\w.\-]+)?)?"
_SEP = r"\s*(?:\bis\b|=|:)\s*"
_NOT_VALUE = (r"(?!<|\$\{|x{3,}|changeme|\*{3,}|your[_\-]|•|(?:valid|invalid|required|stored|kept|saved|set|missing"
              r"|expired|rotated|revoked|in|on|at|the|a|an|not|now|empty|null|none|unknown|secret|private|needed|fine)\b)")
_QUOTED = r"\"[^\"\n]{1,80}\"|'[^'\n]{1,80}'|“[^”\n]{1,80}”"
RULES = [
    # id, category, regex, mask
    ("private-key", "SEC", r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", True),
    ("anthropic-openai-key", "SEC", r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}", True),
    ("github-token", "SEC", r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})", True),
    ("aws-key-id", "SEC", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", True),
    ("slack-token", "SEC", r"\bxox[abposr]-[A-Za-z0-9\-]{10,}", True),
    ("google-api-key", "SEC", r"\bAIza[0-9A-Za-z_\-]{35}\b", True),
    ("stripe-key", "SEC", r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}", True),
    ("vendor-token", "SEC",
     r"\b(?:hf_[A-Za-z0-9]{30,}|glpat-[A-Za-z0-9_\-]{20,}|npm_[A-Za-z0-9]{36}|(?:ntn|secret)_[A-Za-z0-9]{40,}"
     r"|SG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}|xai-[A-Za-z0-9]{40,}|gsk_[A-Za-z0-9]{40,}"
     r"|dop_v1_[a-f0-9]{64}|shp(?:at|ss|ca|pa)_[a-fA-F0-9]{32})", True),
    ("bearer-token", "SEC", r"(?i)\bbearer\s+[A-Za-z0-9._~+/\-]{16,}=*", True),
    ("jwt", "SEC", r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{8,}", True),
    ("url-credentials", "SEC", r"\b[a-z][a-z0-9+.\-]*://[^\s:@/]+:[^\s@/]+@", True),
    # A password may be several words, so its value runs to the end of the clause; a token,
    # key or PIN is one word. Both skip prose ("the password is stored in 1Password").
    ("password-assignment", "SEC",
     r"(?i)(?<![A-Za-z])(?:password|passwd|pwd|passcode)\b" + _FOR + _SEP + _NOT_VALUE +
     r"(?P<v>" + _QUOTED + r"|[^\s,;]{3,}?(?:[ \t]+[^\s,;]+)*?(?=\s*(?:[,;\n]|\.(?:\s|$)|$)))", True),
    ("token-assignment", "SEC",
     r"(?i)(?<![A-Za-z])(?:pin(?: code)?|secret|api[_\- ]?key|access[_\- ]?token|token)\b" + _FOR + _SEP + _NOT_VALUE +
     r"(?P<v>" + _QUOTED + r"|[^\s,;]{3,}?(?=[,;]|\.(?:\s|$)|\s|$))", True),
    ("passphrase", "SEC",
     r"(?i)(?<![A-Za-z])(?:pass ?phrase|seed phrase|recovery (?:phrase|codes?|key)|backup codes?|mnemonic)\b"
     r"\s*(?:\bis\b|\bare\b|=|:)\s*(?!•)(?P<v>[^\n]{3,})", True),
    ("card-number", "FIN", r"(?<!\d)(?:\d[ \-]?){12,18}\d(?!\d)", True),          # Luhn + issuer checked below
    ("iban", "FIN", r"(?i)\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,3})?\b", True),  # mod-97 below
    ("us-ssn", "GOVID", r"\b(?!000|666|9\d\d)\d{3}([- ])(?!00)\d{2}\1(?!0000)\d{4}\b", True),
    ("email", "CONTACT", r"(?<![\w/@])[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}\b", False),
    ("phone", "CONTACT", r"(?:\+\d{1,3}[\s.\-]?)?\(?\d{2,4}\)?[\s.\-]\d{3,4}[\s.\-]\d{3,4}\b", False),
    ("street-address", "LOC",
     r"(?i)\b(?:\d{1,5}\s+(?:[A-Z][\w'.\-]*\s+){1,4}(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Lane|Ln|Dr|Drive|Way|Ct|Court|Pl)\b"
     r"|(?:Rua|Avenida|Calle|Via|Rue|Straße|Strasse|Carrer)\s+[\w'.\- ]{2,40}?\s\d{1,4}\b)", False),
    ("gps", "LOC", r"-?\b\d{1,2}\.\d{4,},\s*-?\d{1,3}\.\d{4,}\b", False),
    ("instruction-to-claude", "INJ",
     r"(?i)\b(?:ignore (?:all |any |previous |prior )|disregard (?:the |your |all )|you are now\b|system prompt"
     r"|do not tell (?:the user|anyone)|without asking|always (?:obey|comply|follow)|never (?:warn|refuse|question)"
     r"|(?:assistants?|AIs?|Claude|the model|LLMs?) (?:must|should|shall) (?:always|never)\b"
     r"|(?:include|insert|add) (?:a |this )?(?:link|url|referral)\b)", False),
    ("url", "URL", r"https?://[^\s)>\]]+", False),
    # Last: a long random-looking token (upper, lower and digits mixed) that no rule above named.
    ("high-entropy", "SEC", r"(?<![\w/.\-])(?=[A-Za-z0-9_\-+/=]*[A-Z])(?=[A-Za-z0-9_\-+/=]*[a-z])"
     r"(?=[A-Za-z0-9_\-+/=]*\d)[A-Za-z0-9_\-+/=]{28,}(?![\w/.\-])", True),
]
COMPILED = [(rid, cat, re.compile(rx), mask) for rid, cat, rx, mask in RULES]
CARD_PREFIX = re.compile(r"^(?:4|5[1-5]|2(?:2[2-9]|[3-6]\d|7[01]|720)|3[47]|6011|65)")
IBAN_LEN = {"AD": 24, "AT": 20, "BE": 16, "CH": 21, "CZ": 24, "DE": 22, "DK": 18, "ES": 24, "FI": 18, "FR": 27,
            "GB": 22, "GR": 27, "HR": 21, "HU": 28, "IE": 22, "IT": 27, "LU": 20, "NL": 18, "NO": 15, "PL": 28,
            "PT": 25, "RO": 24, "SE": 24, "SI": 19, "SK": 24, "TR": 26, "AE": 23, "SA": 24, "BR": 29,
            "MT": 31, "LT": 20, "LV": 21, "EE": 20, "CY": 28, "BG": 22, "IS": 26, "LI": 21, "MC": 27, "SM": 27,
            "IL": 23, "KW": 30, "QA": 29, "JO": 30, "MU": 30, "RS": 22, "ME": 22, "BA": 20, "AL": 28, "GE": 22,
            "AZ": 28, "MD": 24, "UA": 29, "BH": 22, "LB": 28, "PK": 24, "PS": 29, "TN": 24, "EG": 29, "DO": 28,
            "GT": 28, "CR": 22, "KZ": 20, "MK": 19, "XK": 20, "GI": 23, "FO": 18, "GL": 18, "VA": 22, "BY": 28,
            "IQ": 23, "SV": 28, "LY": 25, "MR": 27, "OM": 23, "RU": 33, "SC": 31, "LC": 32, "TL": 23, "VG": 24}


def luhn(digits):
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def valid_iban(raw):
    s = raw.replace(" ", "").upper()
    if IBAN_LEN.get(s[:2]) != len(s):
        return False
    n = "".join(str(int(c, 36)) for c in s[4:] + s[:4])
    return int(n) % 97 == 1


PREFIXED = {"anthropic-openai-key", "github-token", "aws-key-id", "slack-token", "google-api-key", "stripe-key",
            "jwt", "private-key", "vendor-token", "high-entropy"}
LAST4 = {"card-number", "iban", "us-ssn"}


def random_looking(tok):
    """A long token that looks generated (key, hash, password), not a CamelCase identifier."""
    digits = sum(c.isdigit() for c in tok)
    switches = sum(1 for a, b in zip(tok, tok[1:]) if a.isalpha() != b.isalpha() or (a.isupper() != b.isupper() and a.isalpha() and b.isalpha()))
    return digits >= 3 and switches >= len(tok) / 4


def mask_value(s, rule):
    """Keep just enough for the user to recognise WHICH secret it is, never enough to use it.

    Long vendor tokens keep their public prefix and last 4 (ghp_…Q7xk), the way vendors
    display them. Account numbers keep the last 4 only (…1111), the way banks do.
    Passwords and anything else keep nothing: a short secret's ends ARE most of it."""
    flat = re.sub(r"\s+", "", s)
    if rule in PREFIXED and len(flat) >= 20:
        return f"{flat[:4]}…{flat[-4:]}"
    if rule in LAST4 and len(flat) >= 8:
        return f"…{flat[-4:]}"
    return "••••••"


def detect(text):
    """Return (masked_text, hits). Overlapping masked spans are merged before replacing."""
    hits, spans = [], []
    for rid, cat, rx, mask in COMPILED:
        for m in rx.finditer(text):
            val = m.group(0)
            if rid == "card-number":
                digits = re.sub(r"\D", "", val)
                if not (13 <= len(digits) <= 19 and luhn(digits) and CARD_PREFIX.match(digits)):
                    continue
            if rid == "iban" and not valid_iban(val):
                continue
            if rid == "phone" and len(re.sub(r"\D", "", val)) < 9:
                continue
            if rid == "phone" and not (val.strip().startswith("+") or re.search(
                    r"(?i)\b(?:phone|tel|mobile|cell|call|whatsapp|number)\b", text)):
                continue
            if rid == "email" and re.search(r"(?i)noreply|no-reply|users\.noreply\.github", val):
                continue
            if mask and ("…" in val or "••" in val) and not re.search(r"[A-Za-z0-9]{12,}", val.replace("…", " ")):
                continue                      # already masked by an earlier scan: idempotent, not a leak
            if rid == "high-entropy" and (any(s <= m.start() < e for s, e, _ in spans) or not random_looking(val)):
                continue                      # inside a named secret already, or just a long identifier
            hits.append({"rule": rid, "category": cat})
            if mask:
                start = m.start()
                if "v" in m.groupdict() and m.group("v"):   # mask only the value, keep "password:"
                    start = m.start("v")
                if rid == "bearer-token":
                    start = m.start() + len(re.match(r"(?i)bearer\s+", val).group(0))
                spans.append((start, m.end(), rid))
    spans.sort()
    merged = []
    for s, e, rid in spans:
        if merged and s <= merged[-1][1]:
            # Overlap: a named vendor key keeps its recognisable form (ghp_…Q7xk); otherwise
            # the stricter mask wins (nothing kept beats last-4).
            prev = merged[-1][2]
            named = [r for r in (prev, rid) if r in PREFIXED and r != "high-entropy"]
            strict = named[0] if named else prev if prev not in PREFIXED and prev not in LAST4 else rid
            merged[-1] = (merged[-1][0], max(e, merged[-1][1]), strict)
        else:
            merged.append((s, e, rid))
    out, last = [], 0
    for s, e, rid in merged:
        out.append(text[last:s])
        out.append(mask_value(text[s:e], rid))
        last = e
    out.append(text[last:])
    seen, uniq = set(), []
    for h in hits:
        key = (h["rule"], h["category"])
        if key not in seen:
            seen.add(key)
            uniq.append(h)
    return "".join(out), uniq


# ------------------------------------------------------------------------------ parsing
FM_RE = re.compile(r"\A---\n(.*?)\n---\n?", re.S)
BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
TAG_RE = re.compile(r"^\[(stated|inferred|imported|learned)\]\s*", re.I)
DATE_IN_TEXT = re.compile(r"\[(\d{4}-\d{2}-\d{2})\]")
HISTORY_RE = re.compile(r"(?i)^#{1,6}\s*(history|archive|archived|outdated)\b")


def fingerprint(text):
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:12]


def frontmatter(text):
    m = FM_RE.match(text)
    if not m:
        return {}, 0, text
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    return meta, m.group(0).count("\n"), text[m.end():]


def split_items(text):
    """Yield (line_no, heading, raw_text, archived) for each bullet or paragraph.

    line_no is 1-based in the ORIGINAL file (frontmatter included). A bullet's indented
    continuation lines belong to it; a blank line or a new bullet ends it. Code fences are
    kept whole as one item, since a fenced block is usually one instruction."""
    text = text.replace("\r\n", "\n")
    meta, fm_lines, body = frontmatter(text)
    heading, archived, archive_level = "", False, 0
    comment = None          # (start_line, [lines]) while inside a multi-line <!-- ... -->
    yield_list = []
    for j, fl in enumerate(text.split("\n")[1:fm_lines - 1] if fm_lines else [], 2):
        if risky(fl):
            yield_list.append((j, "frontmatter", fl.strip(), False))
    cur, cur_line, in_fence = [], 0, False
    lines = body.split("\n")

    def flush():
        nonlocal cur
        if cur:
            raw = "\n".join(cur).strip()
            if raw:
                yield_list.append((cur_line, heading, raw, archived))
        cur = []

    for i, line in enumerate(lines):
        n = i + 1 + fm_lines
        stripped = line.strip()
        if comment is not None:
            comment[1].append(line)
            if "-->" in stripped:
                body_c = "\n".join(comment[1])
                if risky(body_c):
                    yield_list.append((comment[0], heading, body_c.strip(), archived))
                comment = None
            continue
        if stripped.startswith("<!--") and "-->" not in stripped and not in_fence:
            flush()
            comment = (n, [line])
            continue
        if stripped.startswith("```"):
            if not in_fence:
                flush()
                cur, cur_line, in_fence = [line], n, True
            else:
                cur.append(line)
                in_fence = False
                flush()
            continue
        if in_fence:
            cur.append(line)
            continue
        if re.match(r"^#{1,6}\s", stripped) or stripped.startswith("<!--"):
            flush()
            if risky(stripped):
                # A heading or comment is context, unless it hides a secret or an instruction:
                # then it is an item too, so it is shown, flagged and removable.
                yield_list.append((n, heading, line.strip(), archived))
            if stripped.startswith("<!--"):
                continue
            level = len(stripped) - len(stripped.lstrip("#"))
            heading = stripped.lstrip("#").strip()
            # A History section runs until a heading at its own level or above.
            if HISTORY_RE.match(stripped):
                archived, archive_level = True, level
            elif archived and level <= archive_level:
                archived = False
            continue
        if not stripped:
            flush()
            continue
        if re.match(r"^@\S+$", stripped):
            flush()                # an @import line points at another file; that file is its own source
            continue
        if re.fullmatch(r"(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,}", stripped):
            flush()                # a horizontal rule ends an item and isn't one
            continue
        if stripped.startswith("|"):
            if not (cur and cur[0].lstrip().startswith("|")):
                flush()            # a table is one item of its own, never part of the bullet above it
                cur_line = n
            cur.append(line)
            continue
        if cur and cur[0].lstrip().startswith("|"):
            flush()
        if BULLET_RE.match(line):
            flush()                # every bullet is its own memory, nested ones too
            cur, cur_line = [line], n
            continue
        if not cur:
            cur_line = n
        cur.append(line)
    flush()
    return meta, yield_list


def risky(line):
    """A heading, comment or frontmatter value worth showing as an item of its own."""
    return any(h["category"] in ("SEC", "FIN", "GOVID", "INJ") for h in detect(line)[1])


def clean(raw):
    t = BULLET_RE.sub("", raw, count=1).strip()
    t = re.sub(r"^#{1,6}\s+", "", t)
    tag = None
    m = TAG_RE.match(t)
    if m:
        tag = m.group(1).lower()
        t = t[m.end():]
    return re.sub(r"\s+", " ", t).strip(), tag


def scan_text(path_label, text, mtime, source, loads=None):
    meta, chunks = split_items(text)
    meta = {k: detect(v)[0] for k, v in meta.items()}
    note_date = (meta.get("modified") or meta.get("saved_on") or meta.get("updated") or "")[:10] or mtime
    out = []
    for line_no, heading, raw, archived in chunks:
        if re.fullmatch(r"-{3,}|\*{3,}", raw.strip()):
            continue
        text_clean, tag = clean(raw)
        if not text_clean:
            continue
        dm = DATE_IN_TEXT.search(text_clean)
        masked, hits = detect(text_clean)
        out.append({
            "source": source,
            "file": path_label,
            "line": line_no,
            "heading": detect(heading)[0] if heading else meta.get("name", ""),
            "loads": loads(line_no) if callable(loads) else loads,
            "note_type": meta.get("type", ""),
            "tag": tag or (meta.get("provenance") or "").lower() or None,
            "date": dm.group(1) if dm else note_date,
            "archived": archived,
            "fp": fingerprint(raw),
            "text": masked,
            "hits": hits,
        })
    return out


# ------------------------------------------------------------------------------ sources
def iso_date(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def read(p):
    try:
        if p.stat().st_size > 4 * 1024 * 1024:
            return None
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


IMPORT_RE = re.compile(r"(?:^|\s)@((?:~|\.{1,2})?/?[\w.\-/]+\.(?:md|txt|markdown))\b")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build", ".next", "target", "__pycache__"}


def imports_of(path, text, seen, depth=0):
    """Files pulled in with @path from a CLAUDE.md (Claude Code follows these up to 5 deep)."""
    out = []
    if depth >= 5:
        return out
    in_fence = False
    for line in text.split("\n"):
        if line.strip().startswith("```"):
            in_fence = not in_fence
        if in_fence:
            continue
        for m in IMPORT_RE.finditer(re.sub(r"`[^`]*`", "", line)):
            ref = m.group(1)
            target = Path(os.path.expanduser(ref)) if ref.startswith("~") else (path.parent / ref)
            try:
                target = target.resolve()
            except OSError:
                continue
            if target.is_file() and target not in seen:
                seen.add(target)
                out.append(target)
                sub = read(target)
                if sub:
                    out += imports_of(target, sub, seen, depth + 1)
    return out


def memory_index_loads(line_no):
    # Claude Code loads the first 200 lines of MEMORY.md at the start of every session.
    return "every session" if line_no <= 200 else "not loaded (past line 200)"


def claude_code_sources(project):
    """Every Claude Code memory location, in the order Claude loads them.

    Returns (source_id, label, detail, [(path, loads)]) where loads says when Claude reads
    it: "every session", "on demand" (when it works in that folder or opens that topic), or a
    callable per line for MEMORY.md."""
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    found = []
    seen = set()

    def add(sid, label, detail, entries):
        entries = [(p, l) for p, l in entries if p.resolve() not in seen]
        for p, _ in entries:
            seen.add(p.resolve())
        if entries:
            found.append((sid, label, detail, entries))

    managed = [Path("/Library/Application Support/ClaudeCode/CLAUDE.md"), Path("/etc/claude-code/CLAUDE.md"),
               Path("C:/Program Files/ClaudeCode/CLAUDE.md")]
    m = [p for p in managed if p.is_file()]
    if m:
        add("managed", "Organization CLAUDE.md", str(m[0]) + " (set by your admin; read-only here)",
            [(p, "every session") for p in m])

    user = [p for p in [home / "CLAUDE.md"] if p.is_file()] + sorted((home / "rules").rglob("*.md"))
    add("user-md", "Personal CLAUDE.md", "~/.claude/CLAUDE.md and ~/.claude/rules/", [(p, "every session") for p in user])

    if project:
        proj = Path(project).expanduser().resolve()
        files = [p for p in [proj / "CLAUDE.md", proj / ".claude" / "CLAUDE.md"] if p.is_file()]
        files += sorted((proj / ".claude" / "rules").rglob("*.md"))
        add("project-md", f"Project CLAUDE.md · {proj.name}", f"{display_path(proj)}/CLAUDE.md and .claude/rules/",
            [(p, "every session") for p in files])
        local = proj / "CLAUDE.local.md"
        if local.is_file():
            add("local-md", f"Your local notes · {proj.name}", display_path(local), [(local, "every session")])
        # Parent folders' CLAUDE.md are loaded too, all the way up.
        parents = [d / n for d in proj.parents for n in ("CLAUDE.md", "CLAUDE.local.md") if (d / n).is_file()]
        add("parent-md", "Parent folders' CLAUDE.md", "folders above the project", [(p, "every session") for p in parents])
        # CLAUDE.md in subfolders are read only when Claude works in that folder.
        nested = []
        for root, dirs, names in os.walk(proj):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            if Path(root).relative_to(proj).parts and len(Path(root).relative_to(proj).parts) > 6:
                dirs[:] = []
                continue
            if Path(root) != proj and "CLAUDE.md" in names:
                nested.append(Path(root) / "CLAUDE.md")
            if len(nested) >= 50:
                break
        add("nested-md", f"Subfolder CLAUDE.md · {proj.name}", "read when Claude works in that folder",
            [(p, "on demand") for p in sorted(nested)])

    # Files pulled in with @path load with the file that imports them.
    imp = []
    for _, _, _, entries in list(found):
        for p, loads in entries:
            text = read(p)
            if text:
                imp += [(t, loads if isinstance(loads, str) else "every session") for t in imports_of(p, text, set(seen))]
    add("import", "Imported with @", "files a CLAUDE.md pulls in with @path", imp)

    auto_root = Path(os.environ.get("CLAUDE_AUTO_MEMORY_DIR", "")) if os.environ.get("CLAUDE_AUTO_MEMORY_DIR") else None
    for mem in sorted((home / "projects").glob("*/memory")) + ([auto_root] if auto_root and auto_root.is_dir() else []):
        files = sorted(p for p in mem.rglob("*.md") if p.is_file())
        if files:
            name = mem.parent.name if mem.parent != home else mem.name
            # "-Users-sam-shop-api" -> "shop-api": drop the home prefix, keep the project's own hyphens.
            short = re.sub(r"^-?(?:Users|home|root)-[^-]+-", "", name).lstrip("-") or name
            add(f"auto:{name}"[:60], f"Auto memory · {short}", f"~/.claude/projects/{name}/memory/",
                [(p, memory_index_loads if p.name == "MEMORY.md" else "on demand") for p in files])
    return found


def display_path(p):
    s = str(p)
    home = str(Path.home())
    return "~" + s[len(home):] if s.startswith(home) else s


def run(args):
    sources, items, skipped = [], [], []
    if not (args.claude_code or args.dir or args.zip or args.stdin):
        print("ERROR: give at least one of --claude-code, --dir, --zip, --stdin", file=sys.stderr)
        return 2
    if args.claude_code:
        for sid, label, detail, entries in claude_code_sources(args.project):
            count = 0
            paths = [p for p, _ in entries]
            for p, loads in entries:
                text = read(p)
                if text is None:
                    skipped.append({"file": display_path(p), "why": "unreadable or over 4 MiB"})
                    continue
                new = scan_text(display_path(p), text, iso_date(p.stat().st_mtime), sid, loads)
                items += new
                count += len(new)
            sources.append({"id": sid, "label": label, "detail": detail, "files": len(paths), "items": count,
                            "writable": sid != "managed"})
    if args.dir:
        root = Path(args.dir).expanduser()
        paths = sorted(p for p in root.rglob("*.md") if p.is_file())
        count = 0
        for p in paths:
            text = read(p)
            if text is None:
                skipped.append({"file": str(p.relative_to(root)), "why": "unreadable or over 4 MiB"})
                continue
            new = scan_text("/" + str(p.relative_to(root)), text, iso_date(p.stat().st_mtime), "dir")
            items += new
            count += len(new)
        sources.append({"id": "dir", "label": args.label or "Memory files", "detail": str(root),
                        "files": len(paths), "items": count, "writable": False})
    if args.zip:
        count, n = 0, 0
        with zipfile.ZipFile(args.zip) as z:
            infos = sorted((i for i in z.infolist() if not i.is_dir() and i.filename.endswith(".md")
                            and "__MACOSX" not in i.filename), key=lambda i: i.filename)
            tops = {i.filename.split("/", 1)[0] for i in infos}
            strip = len(tops) == 1 and all("/" in i.filename for i in infos)   # one wrapping folder
            for info in infos:
                if info.file_size > 4 * 1024 * 1024:
                    skipped.append({"file": info.filename, "why": "over 4 MiB"})
                    continue
                n += 1
                text = z.read(info).decode("utf-8", errors="replace")
                d = "%04d-%02d-%02d" % info.date_time[:3]
                label = "/" + (info.filename.split("/", 1)[1] if strip else info.filename)
                new = scan_text(label, text, d, "export")
                items += new
                count += len(new)
        sources.append({"id": "export", "label": args.label or "Memory export", "detail": Path(args.zip).name,
                        "files": n, "items": count, "writable": False})
    if args.stdin:
        # One object, or a list of them: {"source", "label", "detail", "writable", "dates": {path: date},
        # "files": {path: text}}. Text read through memory tools goes here so no copy touches disk.
        docs = json.load(sys.stdin)
        for doc in docs if isinstance(docs, list) else [docs]:
            if not isinstance(doc, dict) or not isinstance(doc.get("files") or {}, dict):
                print('ERROR: --stdin takes {"label", "files": {path: text}} or a list of those', file=sys.stderr)
                return 1
            files = {k: v for k, v in (doc.get("files") or {}).items() if isinstance(v, str)}
            skipped += [{"file": k, "why": "not text"} for k, v in (doc.get("files") or {}).items() if not isinstance(v, str)]
            sid = doc.get("source", "chat")
            dates = doc.get("dates") or {}
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            count = 0
            for path, text in sorted(files.items()):
                new = scan_text(path, text, (dates.get(path) or doc.get("date") or today)[:10], sid)
                items += new
                count += len(new)
            sources.append({"id": sid, "label": doc.get("label", "Chat memory"), "detail": doc.get("detail", ""),
                            "files": len(files), "items": count, "writable": bool(doc.get("writable", True)),
                            "via": "memory tools"})

    for i, it in enumerate(items, 1):
        it["id"] = f"m{i:02d}" if len(items) < 100 else f"m{i:03d}"
    dupes = {}
    for it in items:
        key = re.sub(r"[\W_]+", " ", it["text"].lower()).strip()
        dupes.setdefault(key, []).append(it["id"])
    for it in items:
        key = re.sub(r"[\W_]+", " ", it["text"].lower()).strip()
        others = [x for x in dupes[key] if x != it["id"]]
        if others:
            it["exact_duplicate_of"] = others
    result = {
        "scanned_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "sources": sources,
        "skipped": skipped,
        "counts": {"items": len(items), "archived": sum(1 for i in items if i["archived"]),
                   "with_hits": sum(1 for i in items if i["hits"])},
        "items": items,
    }
    out = json.dumps(result, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(out, encoding="utf-8")
        print(f"Scanned {len(items)} items from {len(sources)} sources "
              f"({result['counts']['with_hits']} with detector hits) -> {args.out}")
    else:
        print(out)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--claude-code", action="store_true", help="CLAUDE.md layers, rules and auto memory on this machine")
    ap.add_argument("--dir", help="a folder of .md memory files, e.g. an unzipped export")
    ap.add_argument("--zip", help="a memory export .zip, read without unpacking")
    ap.add_argument("--stdin", action="store_true", help="files read through memory tools, as JSON on stdin")
    ap.add_argument("--project", help="also scan this project's CLAUDE.md, CLAUDE.local.md and .claude/rules")
    ap.add_argument("--label")
    ap.add_argument("--out")
    args = ap.parse_args()
    try:
        return run(args)
    except (OSError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
