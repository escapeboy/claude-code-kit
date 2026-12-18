#!/usr/bin/env python3
"""Carry the history of spend-ledger 0.1.0 over to 0.2.0.

0.1.0 kept one key per session in the plugin store; 0.2.0 reads
~/.claude/spend-ledger/log/. This sums the old store into
log/<YYYY-MM>-legacy.jsonl. It only reads the store and rebuilds the legacy
files whole, so run it again after the last session on 0.1.0 has ended.
"""
import collections
import glob
import json
import os

BASE = os.path.expanduser("~/.claude")
LOG = os.path.join(BASE, "spend-ledger", "log")
FIELDS = ("turns", "input", "output", "cacheRead", "cacheWrite", "usd")

months = collections.defaultdict(lambda: collections.defaultdict(lambda: dict.fromkeys(FIELDS, 0)))
for path in glob.glob(os.path.join(BASE, "plugins", "store", "spend-ledger_*.json")):
    with open(path, encoding="utf-8") as f:
        store = json.load(f)
    for key, agg in store.items():
        if not key.startswith("m:"):
            continue
        month = key.split(":")[1]
        for row_key, row in agg.items():
            total = months[month][row_key]
            for field in FIELDS:
                total[field] += row[field]

os.makedirs(LOG, exist_ok=True)
for month, rows in sorted(months.items()):
    out = os.path.join(LOG, f"{month}-legacy.jsonl")
    with open(out + ".tmp", "w", encoding="utf-8") as f:
        for row_key, row in rows.items():
            f.write(json.dumps([row_key, row], ensure_ascii=False) + "\n")
    os.replace(out + ".tmp", out)
    export = os.path.join(BASE, "spend-ledger", f"{month}.json")
    if os.path.exists(export):
        os.utime(export, (0, 0))  # the next turn exports the month again
    print(f"{month}: {sum(r['turns'] for r in rows.values())} turns, ${sum(r['usd'] for r in rows.values()):.2f}")
if not months:
    print("No 0.1.0 history found.")
