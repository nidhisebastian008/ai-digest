#!/bin/bash
# Fetches raw material for the daily AI digest.
#
# Every item gets a stable key (arxiv id, youtube id, HN objectID, RSS url).
# Keys already present in out/seen.tsv are dropped, so re-running on a day when
# nothing new was published produces no raw file and no digest.
#
# Exit codes: 0 = new material written to RAW, 2 = nothing new, 1 = error.
set -uo pipefail

DATE=$(date +%F)
OUT_DIR="$HOME/ai-digest/out"
ASSET_DIR="$HOME/ai-digest/assets"
RAW="$OUT_DIR/raw-$DATE.txt"
ITEMS="$OUT_DIR/items-$DATE.tsv"
NEW="$OUT_DIR/new-$DATE.tsv"
SEEN="$OUT_DIR/seen.tsv"
BB_TXT="$OUT_DIR/.bbtranscript-$DATE.txt"
FORCE="${DIGEST_FORCE:-0}"
UA="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"

mkdir -p "$OUT_DIR" "$ASSET_DIR"
: > "$ITEMS"
: > "$BB_TXT"
touch "$SEEN"

log() { echo "[$(date +%T)] $*" >&2; }

# key <TAB> source <TAB> title <TAB> url <TAB> note
emit() {
  local key="$1" src="$2" title="$3" url="$4" note="${5:-}"
  [ -z "$key" ] && return
  printf '%s\t%s\t%s\t%s\t%s\n' "$key" "$src" \
    "$(printf '%s' "$title" | tr '\t\n' '  ')" \
    "$(printf '%s' "$url"   | tr '\t\n' '  ')" \
    "$(printf '%s' "$note"  | tr '\t\n' '  ')" >> "$ITEMS"
}

# ---------- 1. Bloomberg Technology (YouTube transcript) ----------
log "Bloomberg: finding latest episode"
if command -v yt-dlp >/dev/null 2>&1; then
  # The old @BloombergTechnology handle 404s; the channel is now @bloombergtech.
  # Full episodes run ~45 min and aren't consistently titled, clips are under
  # 10 min, so pick the newest upload longer than 30 min.
  LISTING=$(yt-dlp --flat-playlist --print "%(id)s|||%(duration)s|||%(title)s" --playlist-end 25 \
    "https://www.youtube.com/@bloombergtech/videos" 2>/dev/null)
  VIDEO_LINE=$(echo "$LISTING" | awk -F'[|][|][|]' '$2+0 >= 1800' | head -1)
  [ -z "$VIDEO_LINE" ] && VIDEO_LINE=$(echo "$LISTING" | head -1)
  VIDEO_ID=$(echo "$VIDEO_LINE" | cut -d'|' -f1)
  VIDEO_TITLE=$(echo "$VIDEO_LINE" | sed 's/^[^|]*|||[^|]*|||//')
  if [ -n "$VIDEO_ID" ]; then
    # Only pay for the transcript download if this episode is unseen.
    if [ "$FORCE" != "1" ] && cut -f1 "$SEEN" | grep -qx "yt:$VIDEO_ID"; then
      log "Bloomberg: episode $VIDEO_ID already digested, skipping download"
    else
      SUB_BASE="$ASSET_DIR/bbtech-$DATE"
      yt-dlp --skip-download --write-subs --write-auto-subs --sub-format json3 --sub-langs en \
        -o "$SUB_BASE" "https://www.youtube.com/watch?v=$VIDEO_ID" >/dev/null 2>&1
      JSON3=$(ls "$SUB_BASE"*.json3 2>/dev/null | head -1)
      if [ -n "$JSON3" ]; then
        python3 - "$JSON3" > "$BB_TXT" <<'PYEOF'
import json, sys
data = json.load(open(sys.argv[1]))
seen, lines = set(), []
for ev in data.get("events", []):
    for seg in ev.get("segs", []):
        t = seg.get("utf8", "").strip()
        if t and t not in seen:
            seen.add(t)
            lines.append(t)
print(" ".join(lines)[:12000])
PYEOF
      else
        log "Bloomberg: no transcript, falling back to description"
        yt-dlp --skip-download --print "%(description)s" \
          "https://www.youtube.com/watch?v=$VIDEO_ID" 2>/dev/null | head -c 3000 > "$BB_TXT"
      fi
      emit "yt:$VIDEO_ID" bloomberg "$VIDEO_TITLE" "https://www.youtube.com/watch?v=$VIDEO_ID"
    fi
  else
    log "Bloomberg: no episode found in listing"
  fi
else
  log "Bloomberg: yt-dlp not installed, skipping (brew install yt-dlp)"
fi

# ---------- 2. alphaXiv trending papers ----------
log "alphaXiv: scraping homepage"
curl -s --max-time 30 -A "$UA" "https://www.alphaxiv.org/" -o /tmp/ax_home.html
IDS=$(grep -oE '[0-9]{4}\.[0-9]{4,6}' /tmp/ax_home.html | sort -u)
COUNT=0
for id in $IDS; do
  [ "$COUNT" -ge 8 ] && break
  # Skip the page fetch entirely for papers already digested.
  if [ "$FORCE" != "1" ] && cut -f1 "$SEEN" | grep -qx "arxiv:$id"; then continue; fi
  PAGE=$(curl -s --max-time 30 -A "$UA" "https://www.alphaxiv.org/abs/$id")
  TITLE=$(echo "$PAGE" | grep -oE '<title>[^<]*\| alphaXiv</title>' | sed -E 's/<title>(.*) \| alphaXiv<\/title>/\1/')
  [ -z "$TITLE" ] && continue
  DESC=$(echo "$PAGE" | grep -oE '<meta property="og:description" content="[^"]*"' | sed -E 's/.*content="([^"]*)".*/\1/' | head -c 300)
  TITLE=$(python3 -c "import html,sys; print(html.unescape(sys.argv[1]))" "$TITLE")
  DESC=$(python3 -c "import html,sys; print(html.unescape(sys.argv[1]))" "$DESC")
  emit "arxiv:$id" alphaxiv "$TITLE" "https://www.alphaxiv.org/abs/$id" "$DESC"
  COUNT=$((COUNT+1))
done

# ---------- 3. Hugging Face daily papers ----------
log "HF Papers: fetching"
curl -sL --max-time 30 -A "$UA" "https://huggingface.co/papers" -o /tmp/hf_papers.html
python3 - >> "$ITEMS" <<'PYEOF'
import re
html = open('/tmp/hf_papers.html').read()
matches = re.findall(r'href="/papers/(\d{4}\.\d{4,6})"[^>]*class="line-clamp-3[^>]*>([^<]+)', html)
seen, count = set(), 0
for pid, title in matches:
    if pid in seen or count >= 8:
        continue
    seen.add(pid)
    t = " ".join(title.split())
    print(f"arxiv:{pid}\thf\t{t}\thttps://huggingface.co/papers/{pid}\t")
    count += 1
PYEOF

# ---------- 4. arXiv cs.LG / cs.AI new submissions ----------
log "arXiv: new listing"
curl -sL --max-time 30 "https://export.arxiv.org/api/query?search_query=cat:cs.LG+OR+cat:cs.AI&sortBy=submittedDate&sortOrder=descending&max_results=8" -o /tmp/arxiv_new.xml
python3 - >> "$ITEMS" <<'PYEOF'
import re
xml = open('/tmp/arxiv_new.xml').read()
for e in re.findall(r'<entry>(.*?)</entry>', xml, re.S)[:8]:
    title = re.search(r'<title>(.*?)</title>', e, re.S)
    idm = re.search(r'<id>(.*?)</id>', e, re.S)
    if not (title and idm):
        continue
    t = re.sub(r'\s+', ' ', title.group(1)).strip()
    url = idm.group(1).strip()
    pid = re.search(r'(\d{4}\.\d{4,6})', url)
    if pid:
        print(f"arxiv:{pid.group(1)}\tarxiv\t{t}\t{url}\t")
PYEOF

# ---------- 5. Hacker News AI discussions (last 24h) ----------
log "HN: Algolia search"
SINCE=$(( $(date +%s) - 86400 ))
# Algolia has no OR operator ("AI OR LLM" requires every word and matches
# nothing), so query each term separately and merge by objectID.
: > /tmp/hn.json
for term in AI LLM "machine%20learning"; do
  curl -sL --max-time 30 "https://hn.algolia.com/api/v1/search_by_date?tags=story&hitsPerPage=100&query=${term}&numericFilters=created_at_i%3E${SINCE}" >> /tmp/hn.json
  echo >> /tmp/hn.json
done
python3 - >> "$ITEMS" <<'PYEOF'
import json
merged = {}
for line in open('/tmp/hn.json'):
    try:
        for hit in json.loads(line).get("hits", []):
            merged[hit.get("objectID")] = hit
    except Exception:
        continue
hits = sorted(merged.values(), key=lambda h: h.get("points") or 0, reverse=True)
for hit in hits[:8]:
    title = " ".join((hit.get("title") or "").split())
    if not title:
        continue
    oid = hit.get("objectID")
    url = hit.get("url") or f"https://news.ycombinator.com/item?id={oid}"
    note = f"{hit.get('points', 0)} pts, {hit.get('num_comments', 0)} comments"
    print(f"hn:{oid}\thn\t{title}\t{url}\t{note}")
PYEOF

# ---------- 6. Sebastian Raschka — Ahead of AI ----------
log "Raschka: RSS"
curl -sL --max-time 30 "https://magazine.sebastianraschka.com/feed" -o /tmp/raschka.xml
python3 - >> "$ITEMS" <<'PYEOF'
import re
xml = open('/tmp/raschka.xml').read()
for it in re.findall(r'<item>(.*?)</item>', xml, re.S)[:4]:
    title = re.search(r'<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>', it, re.S)
    link = re.search(r'<link>(.*?)</link>', it, re.S)
    if title and link:
        t = " ".join(title.group(1).split())
        u = link.group(1).strip()
        print(f"url:{u}\traschka\t{t}\t{u}\t")
PYEOF

# ---------- 7. Simon Willison's blog ----------
log "Willison: RSS"
curl -sL --max-time 30 "https://simonwillison.net/atom/everything/" -o /tmp/willison.xml
python3 - >> "$ITEMS" <<'PYEOF'
import re
xml = open('/tmp/willison.xml').read()
for e in re.findall(r'<entry>(.*?)</entry>', xml, re.S)[:6]:
    title = re.search(r'<title[^>]*>(.*?)</title>', e, re.S)
    link = re.search(r'<link[^>]*href="([^"]*)"', e)
    if title and link:
        t = " ".join(title.group(1).split())
        u = link.group(1)
        print(f"url:{u}\twillison\t{t}\t{u}\t")
PYEOF

# ---------- dedup against the ledger ----------
# Collapse duplicate keys within this run (same paper via HF + alphaXiv + arXiv),
# then drop anything already in seen.tsv.
awk -F'\t' '!k[$1]++' "$ITEMS" > "$ITEMS.uniq" && mv "$ITEMS.uniq" "$ITEMS"

if [ "$FORCE" = "1" ]; then
  cp "$ITEMS" "$NEW"
  log "FORCE set: ignoring ledger, $(wc -l < "$NEW" | tr -d ' ') items"
else
  awk -F'\t' 'NR==FNR{s[$1]=1;next} !($1 in s)' "$SEEN" "$ITEMS" > "$NEW"
fi

TOTAL=$(wc -l < "$ITEMS" | tr -d ' ')
NEWCOUNT=$(wc -l < "$NEW" | tr -d ' ')
log "Fetched $TOTAL items, $NEWCOUNT new since last digest"

if [ "$NEWCOUNT" -eq 0 ]; then
  rm -f "$RAW" "$BB_TXT"
  exit 2
fi

# ---------- build RAW from new items only ----------
: > "$RAW"
label_for() {
  case "$1" in
    bloomberg) echo "Bloomberg Technology (YouTube)" ;;
    alphaxiv)  echo "alphaXiv trending papers" ;;
    hf)        echo "Hugging Face Daily Papers" ;;
    arxiv)     echo "arXiv new submissions (cs.LG, cs.AI)" ;;
    hn)        echo "Hacker News AI discussions (last 24h)" ;;
    raschka)   echo "Sebastian Raschka — Ahead of AI" ;;
    willison)  echo "Simon Willison's blog" ;;
  esac
}

for src in bloomberg alphaxiv hf arxiv hn raschka willison; do
  BLOCK=$(awk -F'\t' -v s="$src" '$2==s' "$NEW")
  [ -z "$BLOCK" ] && continue
  {
    echo ""
    echo "===== SOURCE: $(label_for "$src") ====="
    if [ "$src" = "bloomberg" ]; then
      echo "Episode: $(echo "$BLOCK" | head -1 | cut -f3)"
      echo "URL: $(echo "$BLOCK" | head -1 | cut -f4)"
      cat "$BB_TXT"
    else
      echo "$BLOCK" | while IFS=$'\t' read -r key s title url note; do
        echo "- [$key] $title — $url"
        [ -n "$note" ] && echo "  $note"
      done
    fi
  } >> "$RAW"
done

log "Raw material written to $RAW ($NEWCOUNT new items)"
echo "$RAW"
