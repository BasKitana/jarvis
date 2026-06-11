"""
Daily memory consolidation for Jarvis.

Reads today's (or yesterday's archived) conversation log, extracts durable facts about
Bassam, and merges them into jarvis_memory.json — skipping duplicates. Safe to run
manually or automatically once per calendar day.

Usage:
    python jarvis_consolidate.py              # consolidate if not already done today
    python jarvis_consolidate.py --force      # run even if already consolidated today
    python jarvis_consolidate.py --dry-run    # show what would be saved, change nothing
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta

HOME = r"C:/Users/kitan/jarvis-public/jarvis-public"
MEMORY_FILE = os.path.join(HOME, "jarvis_memory.json")
STAMP_FILE = os.path.join(HOME, "jarvis_last_consolidate.txt")
CONVO_TODAY = os.path.join(HOME, "Documents", "Personal", "KITANA", "Jarvis Notes",
                            "Memory", "Bassam Convo Today.md")
CONVO_ARCHIVE = os.path.join(HOME, "Documents", "Personal", "KITANA", "Jarvis Notes",
                             "Memory", "Archive")

FORCE = "--force" in sys.argv
DRY = "--dry-run" in sys.argv


def _norm(text):
    t = (text or "").lower().strip()
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _load_memory():
    try:
        return json.load(open(MEMORY_FILE, encoding="utf-8"))
    except Exception:
        return {"profile": {}, "log": []}


def _save_memory(data):
    if not DRY:
        json.dump(data, open(MEMORY_FILE, "w", encoding="utf-8"), indent=2)


def _read_text(path, max_chars=12000):
    try:
        if os.path.exists(path):
            return open(path, encoding="utf-8", errors="ignore").read()[:max_chars]
    except Exception:
        pass
    return ""


def _gather_convo_text():
    parts = []
    yday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    archive = os.path.join(CONVO_ARCHIVE, f"Bassam Convo {yday}.md")
    if os.path.exists(archive):
        parts.append(_read_text(archive, 8000))
    parts.append(_read_text(CONVO_TODAY, 8000))
    return "\n".join(p for p in parts if p.strip())


def _extract_facts(convo_text):
    """Use Claude Haiku via jarvis env keys — import only when we actually have text."""
    if len(convo_text.strip()) < 120:
        return []
    try:
        import anthropic
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                key = winreg.QueryValueEx(k, "ANTHROPIC_API_KEY")[0]
        client = anthropic.Anthropic(api_key=key)
        r = client.messages.create(
            model="claude-haiku-4-5",
            max_tokens=400,
            system=("Extract durable facts about Engineer Bassam from this conversation log. "
                    "Only facts that would matter weeks from now: goals, projects, decisions, "
                    "deadlines, preferences, relationships, firm plans. Skip transient actions "
                    "('opened youtube'), moods, and small talk. Output ONE fact per line, third "
                    "person, under 20 words each. No numbering, no preamble. If nothing durable, "
                    "output exactly NONE."),
            messages=[{"role": "user", "content": convo_text}]
        )
        raw = r.content[0].text.strip()
        if not raw or raw.upper().startswith("NONE"):
            return []
        facts = []
        for line in raw.splitlines():
            line = re.sub(r"^[-*\d.)\s]+", "", line).strip()
            if 8 < len(line) < 160 and not line.endswith("?"):
                facts.append(line)
        return facts
    except Exception as e:
        print(f"[consolidate extract error: {e}]")
        return []


def already_done_today():
    try:
        return open(STAMP_FILE, encoding="utf-8").read().strip() == datetime.now().strftime("%Y-%m-%d")
    except Exception:
        return False


def consolidate(force=False):
    if not force and already_done_today():
        print("[consolidate] already ran today — skip")
        return 0
    convo = _gather_convo_text()
    if len(convo.strip()) < 120:
        print("[consolidate] not enough conversation to consolidate")
        return 0
    facts = _extract_facts(convo)
    if not facts:
        print("[consolidate] no durable facts extracted")
        return 0
    mem = _load_memory()
    log = mem.setdefault("log", [])
    existing = {_norm(e.get("note", "")) for e in log}
    added = 0
    for fact in facts:
        key = _norm(fact)
        if not key or key in existing:
            continue
        if DRY:
            print(f"  would save: {fact}")
        else:
            log.append({"date": datetime.now().strftime("%Y-%m-%d %H:%M"), "note": fact})
            existing.add(key)
        added += 1
    if added and not DRY:
        _save_memory(mem)
        open(STAMP_FILE, "w", encoding="utf-8").write(datetime.now().strftime("%Y-%m-%d"))
    print(f"[consolidate] {added} new fact(s) merged into memory")
    return added


def maybe_run_background():
    """Entry point for jarvis.py — fire-and-forget daemon thread."""
    if not FORCE and already_done_today():
        return
    consolidate(force=FORCE)


if __name__ == "__main__":
    consolidate(force=FORCE)
