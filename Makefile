.PHONY: catalog check test dist validate serve deps

# Both scripts parse frontmatter with PyYAML. Using the same parser for generation and
# validation is deliberate: a regex reader can publish a value the validator read
# differently, so the manifest could disagree with the YAML it was checked against.
deps:
	@python3 -c "import yaml" 2>/dev/null || pip install pyyaml

# Regenerate the README skill catalog from each SKILL.md frontmatter.
catalog:
	@python3 scripts/build_catalog.py
	@python3 scripts/sync_guide.py

# Fail if the catalog is stale, or if any SKILL.md frontmatter won't parse.
# Frontmatter errors fail SOFT in Claude Code — a broken skill still answers to
# /name while auto-invocation silently stops — so this is the only place it surfaces.
check:
	@python3 scripts/build_catalog.py --check
	@python3 scripts/sync_guide.py --check
	@python3 scripts/check_frontmatter.py
	@python3 scripts/check_shared.py

# Regression tests for skills that ship scripts (standard library only).
test:
	@python3 -m unittest desktop/sort-liked-songs/evals/test_scripts.py
	@python3 code/what-claude-knows/evals/test_scripts.py

# One claude.ai-uploadable zip per portable skill, in dist/. The release workflow
# attaches these to each GitHub Release.
dist:
	@python3 scripts/build_dist.py

# What Claude Code itself checks before anyone can install from this marketplace.
# Needs the claude CLI; CI installs a pinned version.
validate:
	@claude plugin validate .

serve:
	@echo "Serving at http://localhost:8000"
	@python3 -m http.server 8000
