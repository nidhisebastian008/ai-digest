# ai-digest

A daily AI/ML digest for macOS. It collects new material from several sources,
has Claude write it up as a two-tier briefing (quick read, then deep dive), and
emails it to you as mobile-friendly HTML.

## Sources

Bloomberg Technology (YouTube captions), alphaXiv, Hugging Face Daily Papers,
arXiv (cs.LG / cs.AI), Hacker News, Ahead of AI, and Simon Willison's blog.

## How it works

1. `scripts/fetch_sources.sh` fetches the sources and drops anything already in
   the ledger, `out/seen.tsv`.
2. `scripts/digest.sh` sends the new items to the `claude` CLI with
   `scripts/prompt_instructions.txt`, retrying up to three times. The ledger is
   updated only once a digest exists, so a failed run loses nothing.
3. `scripts/notify.py` shows a macOS notification.
4. `scripts/send_email.py` renders the digest with `scripts/render_email.py`
   and sends it over SMTP.

## Requirements

macOS, Python 3, the [Claude Code](https://claude.com/claude-code) CLI (logged
in), and `yt-dlp` (`brew install yt-dlp`; without it Bloomberg is skipped).

## Setup

The scripts expect the project at `~/ai-digest`, so clone it there.

```sh
cd ~/ai-digest
mkdir -p out
cp scripts/email.conf.example scripts/email.conf   # then set TO and FROM
```

Store the SMTP password in the login keychain. For Gmail, use an app password.

```sh
security add-generic-password -a you@example.com -s ai-digest-smtp -w
```

Install the launchd jobs. Generation runs hourly from 05:20 and delivery every
30 minutes from 06:00; both do nothing once the day's work is done.

```sh
for f in launchd/*.plist; do
  dest=~/Library/LaunchAgents/$(basename "$f")
  sed "s#__HOME__#$HOME#g" "$f" > "$dest"
  launchctl bootstrap gui/$(id -u) "$dest"
done
```

## Usage

```sh
scripts/digest.sh             # run now
scripts/digest.sh --dry-run   # list new items without calling Claude
scripts/digest.sh --force     # ignore the ledger and rebuild
scripts/digest.sh --status    # ledger stats and last digest
scripts/send_email.py --preview preview.html   # render without sending
```

Edit `scripts/prompt_instructions.txt` to change the audience, sections or tone.

Digests, transcripts, logs and `email.conf` are git-ignored.
