"""
Jarvis data hygiene tool — dedupes and de-junks the JSON state files.

Safe by design: writes a timestamped .bak of every file it touches BEFORE
changing it, and never deletes a meaningful unique fact. Standalone (no heavy
deps), so it runs even if the voice stack can't import.

Usage:
    python jarvis_maintenance.py            # clean memory + updates (writes backups)
    python jarvis_maintenance.py --dry-run  # report only, change nothing
"""
import json
import os
import re
import shutil
import sys
from datetime import datetime

HOME = r"C:/Users/kitan/jarvis-public/jarvis-public"
MEMORY_FILE = os.path.join(HOME, "jarvis_memory.json")
UPDATES_FILE = os.path.join(HOME, "jarvis_updates.json")

DRY_RUN = "--dry-run" in sys.argv


def _backup(path):
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = f"{path}.bak_{stamp}_maintenance"
    shutil.copy2(path, dst)
    return dst


def _norm(text):
    """Normalize a fact/summary for duplicate detection."""
    t = (text or "").lower().strip()
    t = re.sub(r"[^a-z0-9 ]", " ", t)        # drop punctuation
    t = re.sub(r"\s+", " ", t).strip()
    return t


# Phrases that mark a "memory" or "update" entry as junk / model-error noise.
JUNK_MARKERS = (
    "i don't have enough context", "i dont have enough context",
    "could you share more details", "that way i can give you",
    "asking you", "increase quota",
)


def _is_junk(text):
    s = (text or "").strip()
    low = s.lower()
    if len(s) < 8:
        return True
    if not re.search("[a-z]", low):
        return True
    if any(m in low for m in JUNK_MARKERS):
        return True
    return False


def clean_memory():
    if not os.path.exists(MEMORY_FILE):
        print(f"[skip] {MEMORY_FILE} not found")
        return
    data = json.load(open(MEMORY_FILE, encoding="utf-8"))
    log = data.get("log", [])
    seen, kept, dropped_junk, dropped_dup = {}, [], 0, 0
    for entry in log:
        note = entry.get("note", "")
        if _is_junk(note):
            dropped_junk += 1
            continue
        key = _norm(note)
        if key in seen:
            dropped_dup += 1
            # keep the entry with the newer date
            if entry.get("date", "") > kept[seen[key]].get("date", ""):
                kept[seen[key]] = entry
            continue
        seen[key] = len(kept)
        kept.append(entry)
    print(f"[memory] {len(log)} -> {len(kept)} entries "
          f"(dropped {dropped_junk} junk, {dropped_dup} duplicates)")
    if not DRY_RUN and (dropped_junk or dropped_dup):
        bak = _backup(MEMORY_FILE)
        print(f"         backup: {bak}")
        data["log"] = kept
        json.dump(data, open(MEMORY_FILE, "w", encoding="utf-8"), indent=2)
        print("         cleaned file written")


def clean_updates():
    if not os.path.exists(UPDATES_FILE):
        print(f"[skip] {UPDATES_FILE} not found")
        return
    data = json.load(open(UPDATES_FILE, encoding="utf-8"))
    seen, kept, dropped_junk, dropped_dup = set(), [], 0, 0
    for entry in data:
        summ = entry.get("summary", "")
        if _is_junk(summ):
            dropped_junk += 1
            continue
        key = _norm(summ)
        if key in seen:
            dropped_dup += 1
            continue
        seen.add(key)
        kept.append(entry)
    print(f"[updates] {len(data)} -> {len(kept)} entries "
          f"(dropped {dropped_junk} junk, {dropped_dup} duplicates)")
    if not DRY_RUN and (dropped_junk or dropped_dup):
        bak = _backup(UPDATES_FILE)
        print(f"         backup: {bak}")
        json.dump(kept, open(UPDATES_FILE, "w", encoding="utf-8"), indent=2)
        print("         cleaned file written")


if __name__ == "__main__":
    print("=== Jarvis data hygiene" + (" (DRY RUN)" if DRY_RUN else "") + " ===")
    clean_memory()
    clean_updates()
    if "--consolidate" in sys.argv:
        try:
            import jarvis_consolidate
            jarvis_consolidate.consolidate(force=True)
        except Exception as e:
            print(f"[consolidate error: {e}]")
    print("done.")
