# what-claude-knows (claude.ai and Claude Desktop)

The chat version of [`/what-claude-knows`](../../code/what-claude-knows/README.md): a
visual review of what Claude's memory holds about you, with sensitive lines flagged and a
quick Keep / Fix / Delete for each, shown as an artifact.

## Set it up

1. `cd claude-skills/desktop && zip -r what-claude-knows.zip what-claude-knows/`
2. Upload under **Customize → Skills**, with **code execution** on.
3. Ask **"what do you know about me?"** or **"review my memory"**. Say **"demo"** to see
   it on a made-up person first.

## Where it reads from

- **Memory tools** in the chat, when memory is on: every note is read and scanned.
- **The export**: Settings › Your Claude › Export memory gives a .zip; upload it and the
  skill reads it (read-only: changes are then made in Settings or a chat with memory on).

Project memory is separate from your main memory; run it inside the project to review
that. Deleting a chat does not delete memories made from it.

## Applying

Pick on the page, press **Copy plan for Claude**, paste it back. Claude re-reads each note,
finds every line by its fingerprint (a line that changed since the review is skipped),
shows the changes, asks once, writes about ten changes a turn, and checks each note
afterwards. It never writes your `/preferences`; it gives the Settings steps instead.

Shared files (scanner, validator, renderer, page, classify rules, demo) are identical to
the Claude Code copy; `make check` enforces it.
