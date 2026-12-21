# /what-claude-knows: help, first run, config, preferences

Templates used verbatim. Kept out of SKILL.md because they're needed on only a few runs.

## Help

```
/what-claude-knows: everything Claude Code remembers about you, on one page, with the risky parts flagged

Usage:
  /what-claude-knows                 review all memory: personal + this project + auto memory
  /what-claude-knows --no-project    leave this project's CLAUDE.md files out
  /what-claude-knows --project DIR   include another project's CLAUDE.md files
  /what-claude-knows demo            the page with a made-up person; reads nothing
  /what-claude-knows config          defaults
  /what-claude-knows reset           clear preferences (your memory and backups are untouched)

Flow: scan (secrets masked) → the page → you pick → "Copy plan for Claude" → paste here
      → exact diff → your yes → applied, backed up, verified.
Nothing changes until you say yes to the diff.
```

Then, below it, the current settings.

## First run

One line, then carry on with the review:

> First run: I'll read every place Claude Code keeps memory about you, mask any secrets,
> and build a page. Nothing changes unless you approve the exact edits.

## Config

One `AskUserQuestion` round, current value marked:

1. **Project** (header "Project"): include the current project's CLAUDE.md files by
   default (Recommended) / only personal memory and auto memory.
2. **Stale after** (header "Stale"): 6 months (Recommended) / 12 months / never flag age.
3. **Sensitive** (header "Sensitive"): suggest "your call" for stated sensitive memories
   (Recommended) / suggest fixing them down / suggest deleting them.

## Preferences

`~/.claude/skills/<skill-name>/preferences.md`:

```markdown
# /what-claude-knows preferences
Updated: YYYY-MM-DD

## Defaults
- project: include
- stale-after-months: 6
- sensitive: ask

## Learned
<!-- patterns seen in 3+ runs; edit or delete freely -->
```

Write it after the first successful review, not only on `config`.
