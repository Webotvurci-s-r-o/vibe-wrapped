# vibe-wrapped

**Your year with Claude, Spotify Wrapped style, computed 100 % on your own machine.**

One Python file, no dependencies, no uploads. It reads:

| Source | What it uses | Where from |
|---|---|---|
| **Claude Code** | prompts, sessions, tokens, tools, subagents, lines written, commits, API-equivalent cost | `~/.claude/projects/**/*.jsonl` |
| **claude.ai** *(optional)* | conversations, messages, artifacts, projects, connectors, cloud sessions | your data export (zip files or unzipped folder) |
| **GitHub** *(optional)* | commits, PRs, merged PRs, reviews, lines in PRs, contribution calendar | your own `gh` CLI login |

…and writes a single self-contained HTML page of 1080×1350 cards, ready to screenshot for LinkedIn or Instagram.
The page has a strict Content-Security-Policy (`default-src 'none'`): it loads no fonts, scripts or images from anywhere.

![cards](docs/preview.png)

## Quick start

```bash
git clone https://github.com/Webotvurci-s-r-o/vibe-wrapped
cd vibe-wrapped
python3 wrapped.py --name "Your Name"            # Claude Code only
open out/wrapped-2026.html
```

Everything (Python 3.10+):

```bash
python3 wrapped.py \
  --name "Your Name" \
  --export ~/Downloads/claude-export \   # folder with the export zips (or unzipped)
  --github \                             # uses your `gh auth login`
  --public                               # hide project/repo/internal connector names
```

| Flag | |
|---|---|
| `--year 2026` | year to analyse (default: current) |
| `--lang cs\|en` | card language (default `cs`) |
| `--public` | share-safe version: no project names, no repo names, unknown MCP connectors grouped as "other" |
| `--theme NAME\|DIR` | visual theme: a folder in `themes/` or your own (see [themes/webotvurci](themes/webotvurci)) |
| `--png` | also save every card as PNG (needs `pip install playwright && playwright install chromium`) |
| `--claude-dir DIR` | other Claude Code config dir (repeatable) |
| `--code-json FILE` | merge stats collected on another machine (see below) |
| `--out DIR` | output folder (default `out/`) |

Without `--public` you also get `out/stats-YEAR.json` with all numbers.

### Your own look

A theme is a folder with a `theme.css` that overrides the default styles. Files referenced with `url("…")`
(fonts, logo, background) are inlined as data URIs, so the page stays offline. Example:
`python3 wrapped.py --theme webotvurci` or `--theme ./my-theme`.

### More machines

Claude Code keeps logs per machine. On the other machine run (nothing to install, the script goes over stdin):

```bash
ssh other-mac 'python3 - collect-code' < wrapped.py > other-mac.json
python3 wrapped.py --code-json other-mac.json
```

Only aggregated numbers leave that machine, never prompts or code.

### claude.ai export

claude.ai → **Settings → Privacy → Export data**. You get an e-mail with download links; download the zips into one folder and pass it with `--export`.
The links only work in a logged-in browser.

## Privacy

- Nothing is sent anywhere. The only network calls are the GitHub API requests made by your own `gh` CLI when you pass `--github`.
- The tool only counts. It never copies prompt text, code or file contents into the output.
- `--public` removes project names, repository names and connectors that aren't on a small allowlist of public products.
- `.gitignore` excludes `data/`, `out/` and export zips so you can't commit your stats by accident.

Read the code before running it: it's one file, ~1,000 lines, standard library only.

## Notes on the numbers

- **Prompts** count only messages you typed. Tool results, hook output and background task notifications are excluded.
- **Lines written by Claude** and **API value** come from Claude Code's own per-session `cost-state` records. The API value is what the tokens would cost on the pay-as-you-go API, not what you paid on a subscription.
- **Tokens** include prompt-cache reads, which is why the number is huge.
- Claude Code deletes local logs after 30 days by default (`cleanupPeriodDays`). Set it higher in `~/.claude/settings.json` if you want a full year next time.
- **Filling deleted months:** the Claude Code numbers for months whose logs are gone are filled in. The first day of use comes from `~/.claude.json` / `history.jsonl`; every day you were active on GitHub or claude.ai since then counts as a Claude Code day, with intensity growing linearly from `--ramp-from` (default 0.25) of today's level to the full level where the complete logs start. Today's level = each number per active day in the measured period. Output numbers (commits and lines written by Claude) follow your GitHub commits instead of days. Details land in `stats-YEAR.json` under `claude_code.filled`; turn it off with `--no-fill`.
- GitHub search caps detailed PR data at 1,000 PRs; counts are exact.

## License

MIT © Webotvůrci s.r.o.
