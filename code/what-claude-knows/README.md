# /what-claude-knows

Everything Claude remembers about you, on one visual page: what it knows, what's
sensitive, what's wrong or stale, and a one-tap way to clean it up. **The page changes
nothing.** You pick, copy the plan back, see the exact diff, and say yes.

Try it on a made-up person first: `/what-claude-knows demo`.

## What you get

| Section | What it shows |
|---|---|
| **Header** | Counts you can click: memories, sensitive, guesses, secrets, stale, suggested changes |
| **01 Portrait** | Three to seven lines on how Claude sees you, built only from non-sensitive memories, each clickable back to its source |
| **Together** | What several harmless memories reveal when combined (e.g. city + child's school + gym schedule) |
| **02 Map** | Severity bar, category chips, stated vs inferred |
| **03 Triage** | One card at a time, worst first (leaked keys, hidden instructions), with a suggested Keep / Fix / Delete and why. Keys: K F D S ← → |
| **04 Everything** | The full list by severity; sensitive lines blurred until you choose to show them |
| **Plan** | Before/after for every change, then **Copy plan for Claude** |

Decisions are saved with the page, so you can close it and come back.

## What it reads

| Surface | Claude Code (`code/`) | claude.ai / Desktop (`desktop/`) |
|---|---|---|
| Managed, personal and project `CLAUDE.md`, `.claude/rules`, `CLAUDE.local.md` | ✓ | — |
| Auto memory (`~/.claude/projects/*/memory/`) | ✓ | — |
| Cloud-session memory notes (memory tools) | ✓ | ✓ |
| claude.ai memory (memory tools, or the export .zip from Settings) | — | ✓ |

What a surface can't see is listed on the page, never guessed at.

## Sensitivity

24 categories in three levels. **High** (blurred, never in the portrait): secrets and
keys, government IDs, financial accounts, health, children, sexuality, religion,
politics, biometrics, precise location, other people's private facts, hidden
instructions. **Medium**: inferences Claude made, contact details, workplace detail,
finances in general. **Low**: stale, duplicate, conflicting, vague. Full table:
[`references/classify.md`](references/classify.md).

Secrets are found by pattern (with Luhn and IBAN checksums) and masked before anything is
written: the page shows `ghp_…Q7xk`, never the key. A secret is always suggested for
deletion with a reminder to revoke it, because deleting a memory doesn't un-leak a key.

## Applying a plan

```
paste plan ─► dry run (what would change, what changed since the review)
          ─► one yes/no ─► owner-only backup ─► write ─► re-scan to verify ─► report
```

Lines are found by content fingerprint, not line number, so a line edited after the
review is skipped, not overwritten. Pasting the same plan twice is safe: everything reports
as already applied. Backups go to `~/.claude/skills/what-claude-knows/backups/` (folder
mode 0700); delete them once you're happy, since they hold the old lines.

## Install

```bash
cp -r claude-skills/code/what-claude-knows ~/.claude/skills/
```

For claude.ai or Claude Desktop, zip `desktop/what-claude-knows/` and upload it under
**Customize → Skills** with code execution on.

## Commands

| Command | What it does |
|---|---|
| `/what-claude-knows` | Review everything for you and this project |
| `/what-claude-knows --no-project` / `--project DIR` | Leave out, or pick, the project |
| `/what-claude-knows demo` | The same page for a made-up person |
| `what-claude-knows apply …` | Paste the plan from the page |
| `help` · `config` · `reset` | Usage; settings (project, stale after, sensitive policy); reset deletes settings only, never memory |

## Files

```
SKILL.md                    the workflow
references/classify.md      categories, suggestion rules, writing style
references/apply.md         dry run → yes → write → verify
scripts/scan_memory.py      reads every layer, splits into items, masks secrets
scripts/validate_review.py  the page's promises, enforced
scripts/render_page.py      review.json → one self-contained HTML file
scripts/apply_plan.py       dry run, write with backup, verify (Claude Code only)
assets/review-template.html the page
evals/                      demo data and acceptance scenarios
```

The scanner, validator, renderer, template, classify rules and demo are shared with
`desktop/what-claude-knows/` and must stay identical; `make check` enforces it.
