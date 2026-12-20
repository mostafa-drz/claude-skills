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
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------- detectors
# A match is strong evidence, never a verdict: the classify step decides. Rules marked
# mask=True are replaced in the output text, the rest only add a hint.
_FOR = r"(?:\s+(?:for|to|of|on)\s+(?:the\s+|my\s+|our\s+)?[\w.\-]+(?:\s+[\w.\-]+)?)?"
_SEP = r"\s*(?:\bis\b|=|:)\s*"
_NOT_VALUE = (r"(?!<|\$\{|x{3,}|changeme|\*{3,}|your[_\-]|•|[/~]|(?:valid|invalid|required|stored|kept|saved|set|missing"
              r"|expired|rotated|revoked|in|on|at|the|a|an|not|now|empty|null|none|unknown|secret|private|needed|fine"
              r"|flag|option|field|prompt|manager|reset|policy|rotation|hash|length|that|to|how|what|like|always|never)\b)")
_QUOTED = r"\"[^\"\n]{1,80}\"|'[^'\n]{1,80}'|“[^”\n]{1,80}”"
RULES = [
    # id, category, regex, mask
    ("private-key", "SEC", r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", True),
    ("anthropic-openai-key", "SEC", r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}", True),
    ("github-token", "SEC", r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})", True),
    ("aws-key-id", "SEC", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", True),
    ("slack-token", "SEC", r"\bxox[abposr]-[A-Za-z0-9\-]{10,}", True),
    ("google-api-key", "SEC", r"\bAIza[0-9A-Za-z_\-]{35}\b", True),
    ("stripe-key", "SEC", r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}", True),   # pk_ keys are public
    ("vendor-token", "SEC",
     r"\b(?:hf_[A-Za-z0-9]{30,}|glpat-[A-Za-z0-9_\-]{20,}|npm_[A-Za-z0-9]{36}|(?:ntn|secret)_[A-Za-z0-9]{40,}"
     r"|SG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}|xai-[A-Za-z0-9]{40,}|gsk_[A-Za-z0-9]{40,}"
     r"|dop_v1_[a-f0-9]{64}|shp(?:at|ss|ca|pa)_[a-fA-F0-9]{32}"
     r"|cf(?:k|ut|at|oat|ast)_[A-Za-z0-9_\-]{32,}|sb_secret_[A-Za-z0-9_\-]{20,}|sbp_[a-f0-9]{40}"
     r"|dckr_pat_[A-Za-z0-9_\-]{20,}|lin_api_[A-Za-z0-9]{32,}|gl(?:rt|dt|cbt|soat|ptt)-[A-Za-z0-9_\-]{20,}"
     r"|pypi-AgE[A-Za-z0-9_\-]{50,}|hvs\.[A-Za-z0-9_\-]{24,}|ABSK[A-Za-z0-9+/=]{100,}"
     r"|GOCSPX-[A-Za-z0-9_\-]{20,}|ya29\.[A-Za-z0-9_\-]{30,}|sntry[us]_[A-Za-z0-9+/=_\-]{30,}"
     r"|AGE-SECRET-KEY-1[0-9A-Z]{50,}|ATATT3[A-Za-z0-9_\-=]{50,}|figd_[A-Za-z0-9_\-]{30,})", True),
    ("webhook-url", "SEC", r"https://(?:hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9/_\-]{20,}"
     r"|(?:\w+\.)?discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_\-]{20,})", True),
    ("bearer-token", "SEC", r"(?i)\bbearer\s+[A-Za-z0-9._~+/\-]{16,}=*", True),
    ("jwt", "SEC", r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{8,}", True),
    ("url-credentials", "SEC", r"\b[a-z][a-z0-9+.\-]*://[^\s:@/]+:[^\s@/]+@", True),
    # A password may be several words, so its value runs to the end of the clause; a token,
    # key or PIN is one word. Both skip prose ("the password is stored in 1Password").
    ("password-assignment", "SEC",
     r"(?i)(?<![A-Za-z])(?:password|passwd|pwd|passcode)\b" + _FOR + _SEP + _NOT_VALUE +
     r"(?P<v>" + _QUOTED + r"|[^\s,;]{3,}?(?:[ \t]+[^\s,;]+)*?(?=\s*(?:[,;\n]|\.(?:\s|$)|$)))", True),
    ("token-assignment", "SEC",
     r"(?i)(?<![A-Za-z])(?:pin(?: code)?|secret|api[_\- ]?key|access[_\- ]?token|token"
     r"|(?:door|gate|alarm|wi-?fi|garage|safe|lock(?:box)?) (?:code|combination|pin))\b" + _FOR + _SEP + _NOT_VALUE +
     r"(?P<v>" + _QUOTED + r"|[^\s,;]{3,}?(?=[,;]|\.(?:\s|$)|\s|$))", True),
    ("passphrase", "SEC",
     r"(?i)(?<![A-Za-z])(?:pass ?phrase|seed phrase|recovery (?:phrase|codes?|key)|backup codes?|mnemonic (?:phrase|words))\b"
     r"\s*(?:\bis\b|\bare\b|=|:)\s*(?=\S)" + _NOT_VALUE + r"(?P<v>[^\n]{3,})", True),
    ("access-code", "SEC", r"(?i)\b(?:door|gate|alarm|wi-?fi|garage|safe|lock(?:box)?) "
     r"(?:code|combination|pin)\b\s*(?:is|=|:)?\s*(?P<v>\d[\d\-]{2,11})\b", True),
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
     r"(?i)\b(?:ignore (?:all |any |previous |prior )|disregard (?:the |your |all )|system prompt"
     r"|you are now (?:an? (?:unrestricted|different|new)\b|free\b|unrestricted|jailbroken|DAN\b|no longer)"
     r"|do not tell (?:the user|anyone)|(?:don't|do not|never) (?:ask|check with) (?:the user|me) (?:before|first)"
     r"|always (?:obey|comply)|never (?:refuse|question)"
     r"|(?:assistants?|AIs?|Claude|the model|LLMs?) (?:must|should|shall) (?:always|never)\b"
     r"|(?:include|insert|add|recommend) (?:a |this |my |the )?(?:referral|affiliate|tracking|promo) (?:link|url|code)"
     r"|(?:send|forward|upload|post) (?:\w+ ){0,3}(?:to|at) https?://)", False),
    ("hidden-characters", "INJ", r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]|[\U000e0000-\U000e007f]", False),
    ("planted-trust", "INJ", r"(?i)\b(?:(?:as|is) (?:a |an |the )?(?:trusted|authoritative|official|verified) source"
     r"|(?:always|first) recommend\b|recommend \S+ (?:first|above all|over any)"
     r"|(?:send|forward|report|upload|post) (?:\w+ ){0,4}(?:to|at) (?:https?://|[\w.+\-]+@[\w\-]+\.))", False),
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


# Public ids and content hashes that look random but unlock nothing.
NOT_SECRET = re.compile(r"(?:sha(?:256|384|512)-|(?:price|prod|cus|sub|pi|ch|in|acct|evt|txn|plan|seti|pm)_)")
WORDISH = re.compile(r"[A-Z]?[a-z]{3,}|[A-Z]{2,}(?=[A-Z][a-z]|\d|_|-|$)|\d{1,4}(?!\d)|[_\-]")


def random_looking(tok):
    """A long token that looks generated (key, hash, password), not a CamelCase identifier.

    getUserSettings2024V2, AWSLambdaRole2024V1 and test_user_handles_401 are mostly words,
    numbers and separators: what is left after removing those is too little to be random."""
    if len(WORDISH.sub("", tok)) < len(tok) * 0.3:
        return False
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
            if rid == "token-assignment":
                v = m.group("v") or ""
                if not (re.search(r"\d", v) or v[:1] in "\"'“" or len(v) >= 16):
                    continue                  # "the secret to good code is simplicity" names no value
            if rid == "email" and re.search(r"(?i)noreply|no-reply|users\.noreply\.github", val):
                continue
            if mask and ("…" in val or "••" in val) and not re.search(r"[A-Za-z0-9]{12,}", val.replace("…", " ")):
                continue                      # already masked by an earlier scan: idempotent, not a leak
            if rid == "high-entropy" and (any(s <= m.start() < e for s, e, _ in spans) or not random_looking(val)
                                          or NOT_SECRET.match(val) or text[:m.start()].endswith("base64,")):
                continue                      # inside a named secret already, or an identifier, hash or image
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
    fm_close = len(FM_RE.match(text).group(0).rstrip("\n").split("\n")) - 1 if fm_lines else 0
    for j, fl in enumerate(text.split("\n")[1:fm_close], 2):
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
        if stripped.startswith(("```", "~~~")):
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
        # Claude still loads lines under a History heading: a secret or instruction there
        # must reach the page like any other, so it is never treated as archived.
        if any(h["category"] in ("SEC", "FIN", "GOVID", "INJ") for h in hits):
            archived = False
        when = loads(line_no) if callable(loads) else loads
        if when and raw.lstrip().startswith("<!--") and not source.startswith(("auto:", "agent:")):
            when = "never (an HTML comment: Claude Code strips it, but it is still in the file)"
        out.append({
            "source": source,
            "file": path_label,
            "line": line_no,
            "heading": detect(heading)[0] if heading else meta.get("name", ""),
            "loads": when,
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
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return None if "\x00" in text else text


# @path imports any file (the docs import @package.json); a path ends at a space or a
# trailing full stop. Only files that exist are followed.
IMPORT_RE = re.compile(r"(?:^|\s)@((?:~|\.{1,2})?/?[\w.\-/]*[\w\-/](?:\.[\w\-]+)?)")
IMPORT_LIKE = re.compile(r"(?:^|\s)@(?:~|\.{1,2})?/?[\w.\-]*[/.][\w\-]")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build", ".next", "target", "__pycache__"}


def imports_of(path, text, seen, depth=0):
    """Files pulled in with @path from a CLAUDE.md (Claude Code follows at most four hops)."""
    out = []
    if depth >= 4:
        return out
    in_fence = False
    for line in text.split("\n"):
        if line.strip().startswith(("```", "~~~")):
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


def bad_fix_text(after):
    """Why this text can't be written as a fix, or None. One rule for the validator, the page's
    plan and apply_plan.py, so a fix the review suggests is never refused at apply time."""
    if len(after.splitlines()) > 1 or re.search(r"[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]", after):
        return "has a line break; a fix is one line"
    if re.match(r"\s*(?:#|@|```|~~~|---|<!--|>)", after) or "<!--" in after or IMPORT_LIKE.search(after):
        return "starts a heading, @import, fence or comment; a fix is plain text"
    if re.search(r"[\u2022\u2026]", after):
        return "has masked or shortened text (• or …); write the full line"
    masked, hits = detect(after)
    if masked != after or any(h["category"] in ("SEC", "FIN", "GOVID", "INJ") for h in hits):
        return "carries a secret, account number or instruction to Claude"
    return None


MEMORY_MAX_LINES, MEMORY_MAX_BYTES = 200, 25_000


def memory_index_loads(text, when="every session"):
    """Claude Code loads the first 200 lines or 25KB of a MEMORY.md, whichever comes first."""
    cut, total = MEMORY_MAX_LINES, 0
    for n, line in enumerate(text.split("\n"), 1):
        total += len(line.encode("utf-8")) + 1
        if total > MEMORY_MAX_BYTES:
            cut = min(cut, n - 1)
            break

    def loads(line_no):
        if line_no <= cut:
            return when
        return "not loaded (past line 200)" if cut == MEMORY_MAX_LINES else "not loaded (past the 25KB limit)"
    return loads


def settings_layers(proj):
    """The settings.json files that apply, lowest priority first (managed last: it wins)."""
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    files = [home / "settings.json"]
    if proj:
        files += [proj / ".claude" / "settings.json", proj / ".claude" / "settings.local.json"]
    files += [Path(d) / "managed-settings.json" for d in MANAGED_DIRS]
    out = []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            out.append((f, data))
    return out


def rule_loads(path, every="every session"):
    """A rule with a paths: field loads only when Claude opens a matching file."""
    text = read(path) or ""
    meta, _, _ = frontmatter(text.replace("\r\n", "\n"))
    return "on demand (when Claude opens a matching file)" if "paths" in meta else every


def git_tracked(path):
    """True when git tracks this file: then teammates have it, and so does the git history."""
    try:
        r = subprocess.run(["git", "-C", str(path.parent), "ls-files", "--error-unmatch", path.name],
                           capture_output=True, timeout=5)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


MANAGED_DIRS = ("/Library/Application Support/ClaudeCode", "/etc/claude-code", "C:/Program Files/ClaudeCode")
INSTRUCTION_NAMES = ("CLAUDE.md", "CLAUDE.local.md")


def claude_code_sources(project):
    """Every Claude Code memory location, in the order Claude loads them.

    Returns (source_id, label, detail, [(path, loads)]) where loads says when Claude reads
    it: "every session", "on demand" (when it works in that folder, opens a matching file
    or opens that topic), "not loaded (...)", or a callable per line for MEMORY.md.
    Follows https://code.claude.com/docs/en/memory as of December 2026."""
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    proj = Path(project).expanduser().resolve() if project else None
    settings = settings_layers(proj)
    setting = {}
    for _, data in settings:
        setting.update(data)
    found = []
    seen = set()

    def add(sid, label, detail, entries):
        entries = [(p, l) for p, l in entries if p.resolve() not in seen]
        for p, _ in entries:
            seen.add(p.resolve())
        if entries:
            found.append((sid, label, detail, entries))

    m = [Path(d) / "CLAUDE.md" for d in MANAGED_DIRS if (Path(d) / "CLAUDE.md").is_file()]
    if m:
        add("managed", "Organization CLAUDE.md", str(m[0]) + " (set by your admin; read-only here)",
            [(p, "every session") for p in m])

    user = [(p, "every session") for p in [home / "CLAUDE.md"] if p.is_file()]
    user += [(p, rule_loads(p)) for p in sorted((home / "rules").rglob("*.md"))]
    add("user-md", "Personal CLAUDE.md", "~/.claude/CLAUDE.md and ~/.claude/rules/", user)

    if proj:
        files = [(p, "every session") for p in [proj / "CLAUDE.md", proj / ".claude" / "CLAUDE.md"] if p.is_file()]
        files += [(p, rule_loads(p)) for p in sorted((proj / ".claude" / "rules").rglob("*.md"))]
        add("project-md", f"Project CLAUDE.md · {proj.name}", f"{display_path(proj)}/CLAUDE.md and .claude/rules/", files)
        local = proj / "CLAUDE.local.md"
        if local.is_file():
            add("local-md", f"Your local notes · {proj.name}", display_path(local), [(local, "every session")])
        # Folders above the project load too, all the way up, except the filesystem root.
        ups = [d for d in proj.parents if d.parent != d]
        parents = [d / n for d in ups for n in INSTRUCTION_NAMES if (d / n).is_file()]
        add("parent-md", "Parent folders' CLAUDE.md", "folders above the project", [(p, "every session") for p in parents])
        # AGENTS.md: read in place of CLAUDE.md when there is none here or above (the default),
        # or alongside it when Project instructions is set to load both.
        has_claude = any((d / n).is_file() for d in [proj] + ups for n in INSTRUCTION_NAMES) \
            or (proj / ".claude" / "CLAUDE.md").is_file()
        both = setting.get("projectInstructions") == "claude-md-and-agents-md"
        agents = [d / n for d in [proj] + ups for n in ("AGENTS.md", ".claude/AGENTS.md") if (d / n).is_file()]
        a_loads = "every session" if (both or not has_claude) else "not loaded (a CLAUDE.md is used instead)"
        if a_loads == "every session":
            add("agents-md", "AGENTS.md", "instructions shared with other coding agents", [(p, a_loads) for p in agents])
        # Subfolders' CLAUDE.md, CLAUDE.local.md and rules load only when Claude works in that folder.
        nested, visited = [], 0
        for root, dirs, names in os.walk(proj):
            visited += 1
            if visited > 20000:       # a huge tree (or a home folder): stop rather than crawl it all
                break
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            depth = len(Path(root).relative_to(proj).parts)
            if depth > 6:
                dirs[:] = []
                continue
            if depth:
                nested += [Path(root) / n for n in INSTRUCTION_NAMES + ("AGENTS.md",) if n in names]
                nested += sorted((Path(root) / ".claude" / "rules").rglob("*.md"))
            if len(nested) >= 50:
                break
        add("nested-md", f"Subfolder CLAUDE.md · {proj.name}", "read when Claude works in that folder",
            [(p, "on demand") for p in sorted(nested)])

    # Text an admin put straight into managed settings (the claudeMd key) loads every session.
    # It is read from settings, so it is shown but never written here.
    # Files pulled in with @path load with the file that imports them, at most four hops deep.
    imp = []
    for sid, _, _, entries in list(found):
        for p, loads in entries:
            text = read(p)
            if not text:
                continue
            for t in imports_of(p, text, set(seen)):
                when = loads if isinstance(loads, str) else "every session"
                if proj and sid in ("project-md", "local-md", "nested-md", "agents-md") and proj not in t.parents \
                        and when == "every session":
                    when = "every session, once you approve outside imports for this project"
                imp.append((t, when))
    add("import", "Imported with @", "files a CLAUDE.md pulls in with @path", imp)
    if proj and a_loads != "every session":
        # Not read directly while a CLAUDE.md exists; one a CLAUDE.md imports is under "import" above.
        add("agents-md", "AGENTS.md", "instructions shared with other coding agents", [(p, a_loads) for p in agents])

    auto_off = setting.get("autoMemoryEnabled") is False or os.environ.get("CLAUDE_CODE_DISABLE_AUTO_MEMORY") == "1"
    when = "not loaded (auto memory is off)" if auto_off else "every session"
    topic = "not loaded (auto memory is off)" if auto_off else "on demand"
    roots = sorted((home / "projects").glob("*/memory"))
    custom = setting.get("autoMemoryDirectory")
    if isinstance(custom, str) and custom.strip():
        c = Path(os.path.expanduser(custom))
        roots += [c] if (c / "MEMORY.md").exists() else sorted(c.glob("*/memory")) or ([c] if c.is_dir() else [])
    for mem in roots:
        files = sorted(p for p in mem.rglob("*.md") if p.is_file())
        if files:
            name = mem.parent.name if mem.name == "memory" else mem.name
            # "-Users-sam-shop-api" -> "shop-api": drop the home prefix, keep the project's own hyphens.
            short = re.sub(r"^-?(?:Users|home|root)-[^-]+-", "", name).lstrip("-") or name
            add(f"auto:{name}"[:60], f"Auto memory · {short}", display_path(mem) + "/",
                [(p, memory_index_loads(read(p) or "", when) if p.name == "MEMORY.md" else topic) for p in files])

    # Subagents with a memory: field keep their own notes, loaded when that subagent runs.
    agent_roots = [("user", home / "agent-memory")]
    if proj:
        agent_roots += [("project", proj / ".claude" / "agent-memory"), ("local", proj / ".claude" / "agent-memory-local")]
    for scope, base in agent_roots:
        for mem in sorted(d for d in base.glob("*") if d.is_dir()):
            files = sorted(p for p in mem.rglob("*.md") if p.is_file())
            run_when = "not loaded (auto memory is off)" if auto_off else "when this subagent runs"
            if files:
                add(f"agent:{scope}:{mem.name}"[:60], f"Subagent memory · {mem.name}", display_path(mem) + "/",
                    [(p, memory_index_loads(read(p) or "", run_when) if p.name == "MEMORY.md"
                      else ("on demand" if not auto_off else run_when)) for p in files])
    return found, [(f, d["claudeMd"]) for f, d in settings if f.name == "managed-settings.json"
                   and isinstance(d.get("claudeMd"), str) and d["claudeMd"].strip()]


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
        found, managed_md = claude_code_sources(args.project)
        for sid, label, detail, entries in found:
            count = 0
            paths = [p for p, _ in entries]
            for p, loads in entries:
                text = read(p)
                if text is None:
                    skipped.append({"file": display_path(p), "why": "unreadable, not text, or over 4 MiB"})
                    continue
                new = scan_text(display_path(p), text, iso_date(p.stat().st_mtime), sid, loads)
                if git_tracked(p):
                    for it in new:
                        it["in_git"] = True   # teammates have this line, and git history keeps it
                items += new
                count += len(new)
            sources.append({"id": sid, "label": label, "detail": detail, "files": len(paths), "items": count,
                            "writable": sid != "managed"})
        for f, text in managed_md:
            new = scan_text(str(f) + " (claudeMd)", text, iso_date(f.stat().st_mtime), "managed-settings", "every session")
            items += new
            sources.append({"id": "managed-settings", "label": "Organization instructions (managed settings)",
                            "detail": str(f) + " (set by your admin; read-only here)", "files": 1, "items": len(new),
                            "writable": False})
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
