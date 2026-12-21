#!/usr/bin/env python3
"""Generate the README catalog, skills.json and the plugin marketplace from each SKILL.md.

`skills.json` is a PUBLISHED API: mostafa.xyz/lab/claude-skills renders from it.
It is generated, not hand-maintained — before that, 68% of its descriptions had
drifted from their frontmatter and it advertised a Linear-writing skill as having
no side effects, both of which the site was showing.

The frontmatter is the only thing Claude actually reads, so it is the only
source of truth. Every other copy of a skill's description drifted: before this
script existed, 68% of the entries in the old hand-maintained skills.json no
longer matched their frontmatter, and one advertised a Linear-writing skill as
having no side effects.

`.claude-plugin/marketplace.json` is what `/plugin marketplace add` and `npx skills add`
read. Each skill names its plugin in `metadata.bundle`, so moving a skill between bundles
is a one-line frontmatter edit, never a hand edit of the marketplace.

    python3 scripts/build_catalog.py          # rewrite README table, skills.json, marketplace
    python3 scripts/build_catalog.py --check  # fail if either would change (CI)
"""
import json
import re
import sys
from datetime import date
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit(
        "PyYAML is required: the catalog must be built by the same parser that validates\n"
        "the frontmatter, or the published manifest can disagree with its own source.\n"
        "Install it with: pip install pyyaml"
    )

ROOT = Path(__file__).resolve().parent.parent
START = "<!-- BEGIN GENERATED CATALOG -->"
END = "<!-- END GENERATED CATALOG -->"



def top_tags(rows, n):
    counts = {}
    for row in rows:
        for t in set(row["tags"]):
            counts[t] = counts.get(t, 0) + 1
    return sorted(counts, key=lambda t: (-counts[t], t))[:n]

def frontmatter(path: Path) -> dict:
    """Parse the YAML frontmatter. Uses the same parser as check_frontmatter, so a file
    that validates cannot produce a different manifest than the one it was checked as."""
    text = path.read_text()
    if not text.startswith("---\n"):
        return {}
    try:
        parsed = yaml.safe_load(text.split("---\n", 2)[1])
    except yaml.YAMLError:
        # `make check` reports this properly; the catalog just skips the metadata.
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {k: ("" if v is None else v) for k, v in parsed.items()}


def skills():
    for platform in ("code", "desktop"):
        for skill_md in sorted((ROOT / platform).glob("*/SKILL.md")):
            d = skill_md.parent
            fm = frontmatter(skill_md)
            desc = re.sub(r"\s+", " ", str(fm.get("description", ""))).strip()
            # The catalog is an index, not a spec — one sentence is the right size.
            first = re.split(r"(?<=[.!?])\s+", desc)[0] if desc else "_(no description)_"
            meta = fm_block_metadata(fm)
            yield {
                "name": d.name,
                "platform": platform,
                "path": f"{platform}/{d.name}/SKILL.md",
                "summary": first,
                "icon": (d / "icon.svg").exists(),
                # Derived, never hand-set: the frontmatter already states it.
                "side_effects": side_effects(platform, fm, meta),
                "description": desc,
                "trigger": str(meta.get("trigger", "")),
                "tags": [t.strip() for t in str(meta.get("tags", "")).split(",") if t.strip()],
                "bundle": str(meta.get("bundle", "")),
            }


TRUE = ("true", "yes", "on", "1")


def side_effects(platform: str, fm: dict, meta: dict) -> bool:
    """`disable-model-invocation` is a Claude Code field; Desktop skills don't have it,
    and declare no allowed-tools either, so nothing about them is derivable. Publishing
    a Desktop skill that writes files as read-only is the failure this guards."""
    if platform == "desktop":
        return str(meta.get("side_effects", "")).lower() in TRUE
    return str(fm.get("disable-model-invocation", "")).lower() in TRUE


def fm_block_metadata(fm: dict) -> dict:
    """Curated per-skill data that nothing else knows, from the frontmatter `metadata` map."""
    meta = fm.get("metadata")
    return meta if isinstance(meta, dict) else {}


REPO = "https://github.com/mostafa-drz/claude-skills"
MARKETPLACE = "mostafa-skills"  # permanent: users type it after `@` when they install

# One plugin per bundle. Names are permanent too — a renamed plugin is a different plugin
# to every existing install — so add bundles freely but never rename one.
BUNDLES = {
    "git-and-prs": ("Development", "Pull requests, reviews, CI failures, branches and release notes."),
    "dev-workflow": ("Development", "Plan, build in verified increments, check the work, decide what's next."),
    "qa-and-audits": ("Quality", "Browser-driven UI tests and audits, docs, SEO and compliance checks, triage boards."),
    "comms-and-tickets": ("Productivity", "Briefs, replies, status updates, timesheets, and turning threads into tickets."),
    "personal-and-research": ("Personal", "Shopping research, screenshot and handwritten-note memory, wellbeing recaps, a review of what Claude remembers about you."),
    "creative": ("Creative", "Brand-consistent images, voiceovers, short videos, carousels and SVG art."),
    "skill-authoring": ("Meta", "Create, extract, audit and publish Claude skills."),
    "everyday-assistant": ("Personal", "Claude Desktop and claude.ai skills: daily focus, learning, inbox, trips, runbooks, buying, charts, plants, music, memory review."),
}


def marketplace(rows):
    """Bundle skills into plugins with `source: "./"` and `strict: false`, the layout
    anthropics/skills uses: the skills stay where they are and the entry lists them.
    No `version`, so Claude Code tracks the commit SHA and every push is an update."""
    plugins = []
    for bundle, (category, description) in BUNDLES.items():
        paths = [f'./{s["platform"]}/{s["name"]}' for s in rows if s["bundle"] == bundle]
        if not paths:
            continue
        plugins.append({
            "name": bundle,
            "source": "./",
            "strict": False,
            "description": description,
            "category": category.lower(),
            "author": {"name": "Mostafa Darehzereshki", "url": "https://github.com/mostafa-drz"},
            "homepage": REPO,
            "repository": REPO,
            "license": "MIT",
            # The 12 tags most shared across the bundle's skills (ties alphabetical), so the
            # keywords say what the bundle is about rather than what sorts first.
            "keywords": top_tags([s for s in rows if s["bundle"] == bundle], 12),
            "skills": paths,
        })
    return {
        "$schema": "https://www.schemastore.org/claude-code-marketplace.json",
        "name": MARKETPLACE,
        "description": "Mostafa's Claude skills for developer workflows and everyday life, grouped into installable bundles.",
        "owner": {"name": "Mostafa Darehzereshki", "url": "https://github.com/mostafa-drz"},
        "metadata": {"version": "1.0.0"},
        "plugins": plugins,
    }


def manifest(rows):
    """The published catalog consumed by mostafa.xyz. Field shape is deliberately
    unchanged from the hand-maintained version so the site keeps rendering."""
    out = []
    for s in rows:
        e = {
            "name": s["name"],
            "platform": s["platform"],
            "description": s["description"],
            "trigger": s["trigger"],
            "tags": s["tags"],
        }
        if s["icon"]:
            e["icon"] = (
                "https://raw.githubusercontent.com/mostafa-drz/claude-skills/main/"
                f'{s["platform"]}/{s["name"]}/icon.svg'
            )
        e["url"] = f'{REPO}/blob/main/{s["path"]}'
        e["sideEffects"] = s["side_effects"]
        out.append(e)
    return {"updated": date.today().isoformat(), "repo": REPO, "skills": out}


def table(rows):
    out = ["| Skill | What it does | Side effects |", "|---|---|---|"]
    for s in rows:
        icon = (
            f'<img src="{s["platform"]}/{s["name"]}/icon.svg" width="20" height="20" '
            f'alt="" valign="middle"> &nbsp; '
            if s["icon"] else ""
        )
        out.append(
            f'| {icon}[`/{s["name"]}`]({s["path"]}) | {s["summary"]} | '
            f'{"Yes" if s["side_effects"] else "No"} |'
        )
    return "\n".join(out)


def bundles_table(rows):
    """One install line per plugin, the form `claude plugin validate` asks the README for."""
    out = ["| Bundle | Skills | Install in Claude Code |", "|---|---|---|"]
    for bundle, (_, description) in BUNDLES.items():
        names = [s["name"] for s in rows if s["bundle"] == bundle]
        if names:
            out.append(
                f"| **{bundle}** — {description} | {', '.join(f'`{n}`' for n in names)} | "
                f"`/plugin install {bundle} --marketplace mostafa-drz/claude-skills` |"
            )
    return "\n".join(out)


def render():
    rows = list(skills())
    code = [s for s in rows if s["platform"] == "code"]
    desktop = [s for s in rows if s["platform"] == "desktop"]
    parts = [
        START,
        "<!-- Generated by scripts/build_catalog.py from each SKILL.md frontmatter.",
        "     Do not edit by hand: run `make catalog`. -->",
        "",
        f"### Bundles ({len([b for b in BUNDLES if any(s['bundle'] == b for s in rows)])})",
        "",
        bundles_table(rows),
        "",
        f"### Claude Code ({len(code)})",
        "",
        table(code),
        "",
        f"### Claude Desktop ({len(desktop)})",
        "",
        table(desktop),
        "",
        END,
    ]
    return "\n".join(parts)


def main():
    check = "--check" in sys.argv
    rows = list(skills())
    # Before any write, so a bad bundle can't leave skills.json updated and the rest stale.
    unbundled = [s["path"] for s in rows if s["bundle"] not in BUNDLES]
    if unbundled:
        sys.exit(
            "metadata.bundle missing or unknown in: " + ", ".join(unbundled)
            + f"\nKnown bundles: {', '.join(BUNDLES)}"
        )

    mf = ROOT / "skills.json"
    built = manifest(rows)
    have_raw = mf.read_text() if mf.exists() else ""
    # Regenerating on a later day must not produce a date-only diff, or every run
    # creates churn that means nothing and `--check` has to ignore the field to cope.
    try:
        prev = json.loads(have_raw)
        if prev.get("skills") == built["skills"] and prev.get("repo") == built["repo"]:
            built["updated"] = prev.get("updated", built["updated"])
    except (ValueError, AttributeError):
        pass
    want = json.dumps(built, indent=2, ensure_ascii=False) + "\n"
    if check:
        if have_raw != want:
            sys.exit("skills.json is out of date — run `make catalog`.")
    else:
        mf.write_text(want)

    mp = ROOT / ".claude-plugin" / "marketplace.json"
    want_mp = json.dumps(marketplace(rows), indent=2, ensure_ascii=False) + "\n"
    if check:
        if (mp.read_text() if mp.exists() else "") != want_mp:
            sys.exit(".claude-plugin/marketplace.json is out of date — run `make catalog`.")
    else:
        mp.parent.mkdir(exist_ok=True)
        mp.write_text(want_mp)

    readme = ROOT / "README.md"
    text = readme.read_text()
    if START not in text or END not in text:
        sys.exit(f"README.md is missing the {START} / {END} markers.")
    new = text[: text.index(START)] + render() + text[text.index(END) + len(END):]
    if check:
        if new != text:
            sys.exit("README catalog is out of date — run `make catalog`.")
        print(f"catalog + manifest up to date ({len(rows)} skills)")
        return
    readme.write_text(new)
    print(f"catalog + manifest written ({len(rows)} skills)")


if __name__ == "__main__":
    main()
