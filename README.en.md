# imozuru X

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/brand/logo/imozuru-x-lockup-dark.svg">
  <img alt="imozuru X" src="assets/brand/logo/imozuru-x-lockup-light.svg" width="460">
</picture>

[日本語](README.md) | English

`imozuru X` (`imozuru-x`) is a strictly read-only Agent Skill for Claude Code, Codex, Antigravity, and other Agent Skills-compatible AI coding agents. It turns social-media information-seeking and verification research into a 7-axis workflow on X (formerly Twitter), combining isolated search with zero-auth official X oEmbed verification.

## Why This Skill

Unlike web search, X queries rarely evolve and skew toward repetitive monitoring (Teevan et al. 2011), unverified rumours attract crowd support before debunking (Zubiaga et al. 2016), deletions and duplicates distort counts (Olteanu et al. 2019), and running raw Grok CLI loads personal configuration and installed skills into every prompt.

To address these pitfalls, `imozuru X` combines three safeguards: 7-axis search grounded in lateral reading (Wineburg & McGrew) and 4-element verification (Verification Handbook), isolated execution that points `HOME` to a temporary directory linking only `~/.grok` (cutting input tokens by ~74%, from 52,916 to 13,666 in a 190-skill environment), and zero-auth official X oEmbed verification with no browser-cookie scraping.

## Installation

Install via the [skills](https://github.com/vercel-labs/skills) CLI (supports Claude Code, Codex, Antigravity, etc.) or as a Claude Code plugin (or copy `skills/imozuru-x/` manually into your agent's skill directory).

```bash
# Install via skills CLI (Claude Code, Codex, Antigravity, etc.)
npx skills add MaryCache/imozuru-x

# Install as a Claude Code plugin
/plugin marketplace add MaryCache/imozuru-x
/plugin install imozuru-x@imozuru-x
```

Requires Python 3.10+ and authentication via either Grok Build CLI (`grok login --device-auth`, subscription quota) or `XAI_API_KEY` (pay-as-you-go xAI Responses API).

## Usage

Ask Claude Code, Codex, Antigravity, or any compatible AI coding agent naturally:

```
Snowball research on X: trace the origin post and third-party critiques of this tool

Run lateral reading on this X account's history and third-party mentions
```

To run the deterministic CLI scripts directly from the repository root:

```bash
# 1. Check backend auth (consumes no search quota)
python3 skills/imozuru-x/scripts/x_search.py check-auth --json

# 2. Initial overview search with log recording
python3 skills/imozuru-x/scripts/x_search.py search \
  --axis seed --query "your topic" \
  --log research/topic/log.md --json > research/topic/seed.json

# 3. Lateral reading on the source account (history + third-party mentions)
python3 skills/imozuru-x/scripts/x_search.py search \
  --axis source --handle author_handle \
  --json > research/topic/source.json

# 4. Third-party critique excluding the original author
python3 skills/imozuru-x/scripts/x_search.py search \
  --axis critique --query "your topic" \
  --exclude-handles author_handle --json > research/topic/critique.json

# 5. Batch-verify and save via official X oEmbed (no auth required)
python3 skills/imozuru-x/scripts/x_verify.py save \
  --research-dir research/topic \
  --from-search-json research/topic/seed.json --json

# (Create research/topic/map.md separating Known VERIFIED facts from Unknown gaps)

# 6. Mechanically verify every X URL and quote in your report (exit 0 = pass)
python3 skills/imozuru-x/scripts/x_verify.py check-report \
  --research-dir research/topic \
  --report research/topic/map.md --json
```

## 7 Axes, Safety Boundaries & Layout

`scripts/x_search.py` and `scripts/x_verify.py` rely exclusively on the Python 3.10+ standard library, implement zero X write operations, and enforce minimal allowlists on target URLs, redirects, environment variables, and file paths.

| Category | Name / Path | Role |
|---|---|---|
| Search Axes (7) | `seed` / `origin` / `quote` / `thread` / `critique` / `author` / `source` | Initial overview, patient-zero origin, quote posts, thread expansion, third-party critique (excluding author), author follow-ups, account lateral reading |
| Skill Entry | `skills/imozuru-x/SKILL.md` | BANNED rules, 7-axis routing, 5-step workflow, CLI exit code contract |
| Reference | `skills/imozuru-x/references/search-strategy.md` | SNS info-seeking research citations, 4 X tools, 7-axis guide, Grammar of Verification (Known/Unknown) |
| Reference | `skills/imozuru-x/references/backends-and-verify.md` | Grok CLI isolation, xAI API fallback, oEmbed 7 statuses, security boundaries |
| Scripts | `skills/imozuru-x/scripts/x_search.py` / `x_verify.py` | Isolated search CLI, official oEmbed verifier, `sources.md` generator, `check-report` gate |
| Tests | `tests/` | Unit and docs-to-CLI contract test suites (`python3 -m unittest discover -s tests`) |

## License

Released under the [MIT License](LICENSE).
