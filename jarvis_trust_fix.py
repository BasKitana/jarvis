"""Mark ONLY Jarvis's two working folders as trusted in Claude Code so self-fix/builds
never prompt. Scoped deliberately tight — it does NOT mass-trust every project path that
happens to contain 'kitan' (that was an over-broad security smell). Mirrors the in-app
_ensure_claude_trust() in jarvis.py."""
import json
import os

# The only directories Jarvis actually drives Claude Code in (both slash variants, because
# Claude stores trust keyed by the exact path string it was launched with).
TRUSTED_DIRS = [
    r"C:/Users/kitan/jarvis-public/jarvis-public",
    "C:/Users/kitan/jarvis-public",
    r"C:/Users/kitan/jarvis-public/jarvis-public\Documents\Coding",
    "C:/Users/kitan/jarvis-public/Documents/Coding",
]

p = os.path.expanduser("~/.claude.json")
d = json.load(open(p, encoding="utf-8"))
proj = d.setdefault("projects", {})

changed = 0
for path in TRUSTED_DIRS:
    e = proj.setdefault(path, {})
    if not e.get("hasTrustDialogAccepted"):
        e["hasTrustDialogAccepted"] = True
        changed += 1
    e.setdefault("hasCompletedProjectOnboarding", True)

json.dump(d, open(p, "w", encoding="utf-8"), indent=2)
print(f"trusted updates applied: {changed}; scoped to {len(TRUSTED_DIRS)} explicit Jarvis dirs only")
