#!/bin/bash
# Daily AI/ML digest: fetch new sources, synthesize with Claude, notify.
#
# Deduplication: fetch_sources.sh keys every item and drops ones already in
# out/seen.tsv. If nothing new was published, this exits without writing a
# digest file and without calling claude. The ledger is only committed after a
# digest is successfully produced, so a failed run doesn't burn its items.
#
# Flags:
#   --force     ignore the ledger, re-fetch and re-digest everything
#   --dry-run   report what is new and exit without calling claude
#   --status    show ledger stats and the last digest, then exit
set -uo pipefail
cd "$(dirname "$0")/.."

DATE=$(date +%F)
OUT_DIR="$HOME/ai-digest/out"
RAW="$OUT_DIR/raw-$DATE.txt"
NEW="$OUT_DIR/new-$DATE.tsv"
SEEN="$OUT_DIR/seen.tsv"
DIGEST="$OUT_DIR/digest-$DATE.md"
LOG="$OUT_DIR/run-$DATE.log"
INSTRUCTIONS_FILE="$HOME/ai-digest/scripts/prompt_instructions.txt"
PROMPT_FILE="$OUT_DIR/prompt-$DATE.txt"

DRY_RUN=0
export DIGEST_FORCE=0
for arg in "$@"; do
  case "$arg" in
    --force)   DIGEST_FORCE=1 ;;
    --dry-run) DRY_RUN=1 ;;
    --status)
      touch "$SEEN"
      echo "Ledger: $(wc -l < "$SEEN" | tr -d ' ') items seen"
      echo "Oldest: $(head -1 "$SEEN" | cut -f2)   Newest: $(cut -f2 "$SEEN" | sort | tail -1)"
      LAST=$(ls -t "$OUT_DIR"/digest-*.md 2>/dev/null | head -1)
      echo "Last digest: ${LAST:-none}"
      exit 0 ;;
    *) echo "Unknown flag: $arg" >&2; exit 1 ;;
  esac
done

# launchd fires this hourly so a run the Mac slept through gets retried. Once
# today's digest is written (or there was nothing new), later runs are no-ops.
DONE_MARKER="$OUT_DIR/.done-$DATE"
if [ "$DRY_RUN" -eq 0 ] && [ "$DIGEST_FORCE" -eq 0 ] && [ -e "$DONE_MARKER" ]; then
  echo "Today's digest already done: $DIGEST (use --force to rebuild)"
  exit 0
fi

LOCK_DIR="$OUT_DIR/.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  if kill -0 "$(cat "$LOCK_DIR/pid" 2>/dev/null)" 2>/dev/null; then
    echo "Another digest run is in progress (pid $(cat "$LOCK_DIR/pid")), exiting."
    exit 0
  fi
  rm -rf "$LOCK_DIR" && mkdir "$LOCK_DIR"
fi
echo $$ > "$LOCK_DIR/pid"
trap 'rm -rf "$LOCK_DIR"' EXIT

# Keep the Mac from sleeping mid-run. Previous failures were the machine
# dropping back to sleep during synthesis ("Stream watchdog detected system
# suspend"). -i blocks idle sleep, -m disk sleep, -s full system sleep -- but
# -s is honoured only on AC power, and nothing here can override a lid-closed
# sleep on battery. The in-run retry below is what covers those.
caffeinate -ims -w $$ &

# Dry runs report to the terminal; real runs go to the daily log.
if [ "$DRY_RUN" -eq 0 ]; then
  exec >> "$LOG" 2>&1
fi
echo "=== Run started $(date) (force=$DIGEST_FORCE dry_run=$DRY_RUN) ==="

POWER=$(pmset -g batt 2>/dev/null | head -1 | sed -E "s/.*'(.*)'.*/\1/")
echo "Power source: ${POWER:-unknown}"
if [ "$POWER" != "AC Power" ]; then
  echo "NOTE: on battery, so 'caffeinate -s' is inert (AC only). A lid-closed or"
  echo "      low-battery sleep can still cut synthesis short."
fi

# On a scheduled wake, Wi-Fi takes a few seconds to reassociate. Without this
# the fetch fails instantly and the day waits for the next hourly slot.
echo "Waiting for network..."
NET=0
for i in $(seq 1 30); do
  if curl -sf --max-time 3 -o /dev/null https://www.google.com/generate_204; then
    NET=1; echo "Network up after ~$(( (i-1) * 2 ))s."; break
  fi
  sleep 2
done
[ "$NET" -eq 1 ] || echo "WARNING: no network after 60s; fetching anyway."

echo "Fetching sources..."
./scripts/fetch_sources.sh
FETCH_RC=$?

if [ "$FETCH_RC" -eq 2 ]; then
  echo "Nothing new published since the last digest. No file written."
  echo "Done: $(date)"
  if [ "$DRY_RUN" -eq 0 ]; then
    touch "$DONE_MARKER"
    HEADLINE="Nothing new since the last digest." DATE="$DATE" \
      python3 "$HOME/ai-digest/scripts/notify.py" 2>/dev/null || true
  fi
  exit 0
fi

if [ "$FETCH_RC" -ne 0 ] || [ ! -s "$RAW" ]; then
  echo "Fetch failed (rc=$FETCH_RC) or raw file empty, aborting."
  exit 1
fi

NEWCOUNT=$(wc -l < "$NEW" | tr -d ' ')
echo "$NEWCOUNT new items this run:"
cut -f2,3 "$NEW"

if [ "$DRY_RUN" -eq 1 ]; then
  echo "Dry run: stopping before synthesis, ledger not updated."
  exit 0
fi

cat "$INSTRUCTIONS_FILE" > "$PROMPT_FILE"
echo "" >> "$PROMPT_FILE"
echo "RAW MATERIAL:" >> "$PROMPT_FILE"
cat "$RAW" >> "$PROMPT_FILE"

echo "Synthesizing digest with claude..."
# All source material is inlined in the prompt. With tools enabled, headless
# runs tried WebFetch, got permission-denied, and burned time before writing.
#
# Retried in-run: a sleep/wake during synthesis trips claude's stream watchdog
# and produces nothing. Before this, that surrendered the whole slot to the next
# hourly retry, which is how single interruptions became whole missing days.
ATTEMPTS=3
for attempt in $(seq 1 "$ATTEMPTS"); do
  [ "$attempt" -gt 1 ] && echo "Retry $attempt/$ATTEMPTS at $(date +%H:%M:%S)..."
  claude -p "$(cat "$PROMPT_FILE")" --output-format text --tools "" \
    --no-session-persistence > "$DIGEST.tmp" 2>>"$LOG"
  CLAUDE_RC=$?
  sed -n '/^## /,$p' "$DIGEST.tmp" > "$DIGEST"
  [ -s "$DIGEST" ] && break
  if [ "$attempt" -lt "$ATTEMPTS" ]; then
    KEPT="$OUT_DIR/failed-$DATE-$(date +%H%M%S).txt"
    mv "$DIGEST.tmp" "$KEPT" 2>/dev/null
    echo "Attempt $attempt produced nothing (claude rc=$CLAUDE_RC); kept $KEPT, waiting 60s."
    sleep 60
  fi
done

if [ ! -s "$DIGEST" ]; then
  FAILED="$OUT_DIR/failed-$DATE-$(date +%H%M%S).txt"
  mv "$DIGEST.tmp" "$FAILED" 2>/dev/null
  rm -f "$DIGEST" "$PROMPT_FILE"
  echo "Digest synthesis produced nothing after $ATTEMPTS attempts (claude rc=$CLAUDE_RC)."
  echo "Aborting send. Ledger NOT updated, so the next run retries these items."
  echo "Claude output kept at $FAILED:"
  head -c 500 "$FAILED" 2>/dev/null; echo
  exit 1
fi
rm -f "$DIGEST.tmp" "$PROMPT_FILE"

# Commit to the ledger only now that a digest exists on disk.
awk -F'\t' -v d="$DATE" 'BEGIN{OFS="\t"} {print $1, d, $2, $3}' "$NEW" >> "$SEEN"
echo "Ledger updated: +$NEWCOUNT items (total $(wc -l < "$SEEN" | tr -d ' '))"
touch "$DONE_MARKER"

echo "Sending macOS notification..."
HEADLINE=$(grep -m1 -A2 "^## Top Papers" "$DIGEST" | tail -1 | cut -c1-150)
export HEADLINE DATE
python3 "$HOME/ai-digest/scripts/notify.py" || echo "osascript notification failed (non-fatal)"

echo "Emailing digest..."
# Non-fatal: the digest is already on disk and the ledger is committed, so a
# mail failure must not fail the run or block tomorrow's.
python3 "$HOME/ai-digest/scripts/send_email.py" --date "$DATE" --once --not-before 06:00 \
  || echo "Email send failed (non-fatal); digest is still at $DIGEST"

echo "Digest saved to: $DIGEST"
echo "Done: $(date)"
