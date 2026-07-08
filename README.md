# AlphaXiv Daily Sync

Daily AlphaXiv paper fetcher plus optional deep reading with either Codex CLI or Claude CLI.

The workflow is:

1. Fetch trending papers from `https://www.alphaxiv.org/`.
2. Deduplicate against recent AlphaXiv notes in an Obsidian/Git vault.
3. Generate the daily markdown scaffold.
4. Ask Codex or Claude to fill the deep-reading sections using the existing `.claude/commands/alphaxiv-deep-read.md` logic.
5. Commit and push the completed note.

## Files

```text
daily-arxiv-sync.sh       Main entrypoint
fetch_alphaxiv.py         AlphaXiv fetcher and markdown scaffold generator
fetch_hf_papers.py        HuggingFace Daily Papers helper
manual_fetch.md           Manual fallback notes
com.alphaxiv.daily.plist  macOS launchd example
.env.example              Runtime configuration template
requirements.txt          Python dependencies
```

Runtime logs, `.env`, and Python caches are intentionally ignored by git.

## Quick Start

```bash
git clone https://github.com/casillas-qf/alphaxiv_daily_sync.git
cd alphaxiv_daily_sync

python3 -m pip install -r requirements.txt
python3 -m playwright install chromium

cp .env.example .env
chmod +x daily-arxiv-sync.sh fetch_alphaxiv.py fetch_hf_papers.py
```

Edit `.env` for your machine:

```bash
OBSIDIAN_VAULT=/root/data/AGI-Frontier
REPO_DIR=/root/data/AGI-Frontier
DEEP_READ_EXECUTOR=codex
CODEX_BIN=/root/.local/bin/codex
```

Then run:

```bash
./daily-arxiv-sync.sh
```

## Executor Selection

Set `DEEP_READ_EXECUTOR` in `.env` or the environment:

```bash
DEEP_READ_EXECUTOR=codex ./daily-arxiv-sync.sh
DEEP_READ_EXECUTOR=claude ./daily-arxiv-sync.sh
DEEP_READ_EXECUTOR=none ./daily-arxiv-sync.sh
```

Supported values:

- `codex`: runs `codex exec` with `approval=never` and `danger-full-access`.
- `claude`: runs `claude -p`.
- `none`: fetches the scaffold only; the script will not push an incomplete deep-read note.

Useful knobs:

```bash
DEEP_READ_TIMEOUT_SECONDS=1800
MAX_RETRIES=5
ALPHAXIV_LOOKBACK_DAYS=30
ENABLE_GIT_PUSH=true
```

## Cron Example

This runs daily at 21:00 Beijing time on a UTC server:

```cron
0 13 * * * /root/code/auto_shell/alphaxiv_daily_sync/daily-arxiv-sync.sh
```

## Telegram Notifications

Telegram notifications are optional. Put secrets in `.env`, never in committed files:

```bash
TG_BOT_TOKEN=123456:secret
TG_CHAT_ID=8299006948
```

## Output

Daily notes are written under:

```text
$OBSIDIAN_VAULT/FrontierPaper/alphaXiv解读/YYYY/MM/YYYY.MM.DD-AlphaXiv-Top10.md
```

The target vault must be a git repository when `ENABLE_GIT_PUSH=true`.

## Manual Fallback

If both CLIs are unavailable:

1. Run `DEEP_READ_EXECUTOR=none ./daily-arxiv-sync.sh` to generate the scaffold.
2. Open the generated markdown in the vault.
3. Ask Codex or Claude manually to follow `.claude/commands/alphaxiv-deep-read.md` and fill remaining `待补充` sections.
