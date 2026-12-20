# /what-claude-knows

Everything Claude remembers about you, on one visual page: what it knows, what's
sensitive, what's wrong or stale, and a one-tap way to clean it up. **The page changes
nothing.** You pick, copy the plan back, see the exact diff, and say yes.

Try it on a made-up person first: `/what-claude-knows demo`. In Claude Code it runs only
when you type `/what-claude-knows` (it can write to your memory files, so it never starts
on its own); in claude.ai and Claude Desktop, "what do you know about me?" is enough.

## What you get

| Section | What it shows |
|---|---|
| **Header** | Counts you can click (memories, sensitive, suggested changes, guesses, about other people), and one button: **Review N flagged memories** |
| **01 Portrait** | Three to seven lines on how Claude sees you, built only from non-sensitive memories, each clickable back to its source |
| **Together** | What several harmless memories reveal when combined (e.g. street + child's school + running route) |
| **02 Triage** | One card at a time, worst first (leaked keys, hidden instructions), with a suggested Keep / Fix / Delete and why. Keys: K F D S ← → |
| **03 Map** | Severity bar, category chips, stated vs inferred |
| **04 Everything** | The full list by severity, each with when Claude loads it; sensitive lines and anything about other people blurred until you choose to show them |
| **Plan** | Before/after for every change, then **Copy plan for Claude**. Accept-all has an undo |

Decisions are saved in the browser until you copy the plan, then cleared. The page makes
no network requests: no fonts, scripts or images from anywhere else.

## What it reads

| Surface | Claude Code (`code/`) | claude.ai / Desktop (`desktop/`) |
|---|---|---|
| Managed, personal and project `CLAUDE.md`, `.claude/rules` (path-scoped ones marked on demand), `CLAUDE.local.md`, `AGENTS.md` | ✓ | — |
| `CLAUDE.md` in parent folders and subfolders, files imported with `@path` (up to four hops) | ✓ | — |
| Auto memory (`~/.claude/projects/*/memory/` or your `autoMemoryDirectory`), with what's past MEMORY.md's 200-line / 25KB load limit | ✓ | — |
| Subagent memory (`~/.claude/agent-memory/`, `.claude/agent-memory/`, `.claude/agent-memory-local/`) | ✓ | — |
| Cloud-session memory notes (memory tools) | ✓ | ✓ |
| claude.ai memory (memory tools, or the export .zip from Settings) | — | ✓ |

What a surface can't see (past-chat search, project knowledge, other machines) is listed
on the page, never guessed at.

**Stored vs loaded.** Each memory says when Claude reads it: every session, on demand, or
never (an HTML comment, a line past MEMORY.md's limit, auto memory switched off). A line
Claude never reads can still leak: it's in the file, and in git when the file is tracked.
The page marks those `in git`: teammates have the line, and git history keeps it after
you delete it. To check the page against Claude Code itself, run `/memory` (every memory
file, and the auto memory switch) or `/context all` (what loaded this session).

**Forgetting is more than deleting a line.** Deleting a memory doesn't delete the chats it
came from, and deleting a chat doesn't delete the memory. On claude.ai, removed memory
can be kept for up to 30 days. A key that was ever in memory stays exposed until you
revoke it. To stop new memories: in Claude Code, the auto memory switch in `/memory`
(`autoMemoryEnabled`) or `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`; on claude.ai, pause or reset
memory, use an incognito chat, or turn off "Include sensitive topics in memory".

## Sensitivity

24 categories in three levels. **High** (blurred, never in the portrait): secrets and
keys, government IDs, financial accounts, health, children, sexuality, religion,
politics, ethnicity, biometrics, legal and immigration status, home address and exact
places, hidden instructions (including invisible characters and "trusted source" lines
planted to steer recommendations). **Medium**: other people (blurred too), guesses Claude made,
contact details, confidential work, money situation, rules that make Claude less careful.
**Low**: stale, duplicate, conflicting, preferences and everyday context. Full table:
[`references/classify.md`](references/classify.md).

Secrets are found by pattern (vendor keys, `NAME_PASSWORD=` lines, passphrases and
recovery codes, door and wifi codes, webhook URLs, long random tokens, cards and IBANs
with their checksums) and masked
before anything is written: the page shows `ghp_…Q7xk`, never the key. That includes
secrets hidden in headings, comments and frontmatter. A secret is always suggested for
deletion with a reminder to revoke it, because deleting a memory doesn't un-leak a key.

## Applying a plan

```
paste plan ─► dry run (what would change, what changed since the review)
          ─► one yes/no ─► owner-only backup ─► write ─► re-scan to verify ─► report
```

The plan you paste holds no memory text, so deleting a line doesn't put it back into the
chat. Every change is checked against the scan (a forged or edited plan can't reach any
other file), found again by content fingerprint (a line edited after the review is
skipped, not overwritten), and a fix must be one plain line (no headings, `@imports` or
masked text). Line endings are kept. Pasting the same plan twice is safe: everything
reports as already applied, even where two lines are identical. Backups go to `~/.claude/skills/what-claude-knows/backups/` (folder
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
scripts/cleanup.py          removes the run's private work folder, and nothing else
assets/review-template.html the page
evals/                      demo data and acceptance scenarios
```

The scanner, validator, renderer, clean-up script, template, classify rules and demo are shared with
`desktop/what-claude-knows/` and must stay identical; `make check` enforces it.
