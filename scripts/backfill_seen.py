#!/usr/bin/env python3
"""Seed out/seen.tsv from existing raw-*.txt files.

Without this the first deduplicated run treats every previously-digested paper
as new. HN stories are intentionally skipped: their objectID is not recoverable
from the old raw format, and the HN source only ever queries the last 24h, so
old stories cannot resurface anyway.
"""
import glob, os, re, sys

OUT = os.path.expanduser("~/ai-digest/out")
SEEN = os.path.join(OUT, "seen.tsv")

existing = {}
if os.path.exists(SEEN):
    for line in open(SEEN):
        parts = line.rstrip("\n").split("\t")
        if parts and parts[0]:
            existing[parts[0]] = line.rstrip("\n")

found = {}  # key -> (date, source, title)

def add(key, date, source, title):
    if key in existing:
        return
    if key not in found or date < found[key][0]:
        found[key] = (date, source, title)

for path in sorted(glob.glob(os.path.join(OUT, "raw-*.txt"))):
    date = re.search(r"raw-(\d{4}-\d{2}-\d{2})\.txt", path).group(1)
    section = ""
    for line in open(path, errors="replace"):
        line = line.rstrip("\n")
        m = re.match(r"===== SOURCE: (.*?) =====", line)
        if m:
            section = m.group(1)
            continue
        vid = re.match(r"URL: https://www\.youtube\.com/watch\?v=([\w-]+)", line)
        if vid:
            add(f"yt:{vid.group(1)}", date, "bloomberg", "(backfilled episode)")
            continue
        pid = re.match(r"- \[(\d{4}\.\d{4,6})\]\s*(.*)", line)
        if pid:
            add(f"arxiv:{pid.group(1)}", date, "paper", pid.group(2).strip()[:200])
            continue
        pid = re.search(r"(?:arxiv\.org/abs/|huggingface\.co/papers/)(\d{4}\.\d{4,6})", line)
        if pid and line.startswith("- "):
            title = line[2:].split("—")[0].strip()
            add(f"arxiv:{pid.group(1)}", date, "paper", title[:200])
            continue
        if line.startswith("- ") and ("Raschka" in section or "Willison" in section):
            parts = line[2:].rsplit("—", 1)
            if len(parts) == 2 and parts[1].strip().startswith("http"):
                url = parts[1].strip()
                src = "raschka" if "Raschka" in section else "willison"
                add(f"url:{url}", date, src, parts[0].strip()[:200])

if not found:
    print("Nothing to backfill.")
    sys.exit(0)

with open(SEEN, "a") as f:
    for key, (date, source, title) in sorted(found.items(), key=lambda kv: kv[1][0]):
        f.write(f"{key}\t{date}\t{source}\t{title}\n")

by_src = {}
for _, (_, source, _) in found.items():
    by_src[source] = by_src.get(source, 0) + 1
print(f"Backfilled {len(found)} items into {SEEN}")
for s, n in sorted(by_src.items(), key=lambda kv: -kv[1]):
    print(f"  {s}: {n}")
