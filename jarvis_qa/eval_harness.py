"""
Jarvis eval harness — the measurable foundation for "making him smarter".

Three suites, all OFFLINE and side-effect-free:
  1. ROUTING  — labeled (utterance -> expected route) cases via the oracle (real branch order,
                stubbed handlers). Catches routing regressions when the brain changes.
  2. ROUTE_MODEL — jarvis_smart.smart_route picks the right model (chat=cheap, hard=strong).
  3. MEMORY   — jarvis_smart.rank_facts surfaces the relevant fact for a query.

Run:
    python jarvis_qa\eval_harness.py          # exits non-zero if score < THRESHOLD
    python jarvis_qa\eval_harness.py -v       # verbose: print every case

Add a case whenever you fix a bug or add a capability — that's how the score goes up
without silent regressions.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, r"C:\Users\kitan")   # so `import jarvis_smart` resolves

VERBOSE = "-v" in sys.argv or "--verbose" in sys.argv
THRESHOLD = 0.90   # fail the run if overall pass-rate drops below this

# --- Suite 1: routing (uses the safe oracle) --------------------------------
from oracle import J, route  # noqa: E402

J.handle_memory_system = lambda *a, **k: None
J.list_agents = lambda: ["Researcher", "Writer", "Planner", "Critic"]

ROUTING_CASES = [
    ("shut up", "quiet"),
    ("be quiet jarvis", "quiet"),
    ("restart yourself", "restart"),
    ("fix yourself the thing where you mishear me", "self_fix"),
    ("what time is it", "time"),
    ("what's the date today", "time"),
    ("system status", "system_status"),
    ("play jimmy cooks by drake", "spotify"),
    ("play some music", "spotify"),
    ("pause", "media"),
    ("next song", "media"),
    ("open youtube", "open"),
    ("open vs code", "open"),
    ("search the web for the price of bitcoin", "web_search"),
    ("research quantum computing", "web_search"),
    ("look it up", "web_search"),
    ("take a note that I want to learn rust", "note"),
    ("remind me in 20 minutes to drink water", "reminder_set"),
    ("what are my reminders", "list_reminders"),
    ("lock the pc", "power"),
    ("close this tab", "close"),
    ("check my email", "inbox"),
    ("any sales today", "stripe"),
    ("build me a todo list app", "claude_code"),
    ("ask my researcher to compare two laptops", "agents"),
    ("what's on my screen", "screen_vision"),
    ("turn the volume up", "volume"),
]

# --- Suite 2 & 3 need jarvis_smart directly (no jarvis import) ---------------
try:
    import jarvis_smart as smart
except Exception as e:   # pragma: no cover
    smart = None
    _smart_err = e

FAST, STRONG = "haiku", "opus"
HEAVY_CUES_SAMPLE = ["write code", "business plan", "database schema"]

ROUTE_MODEL_CASES = [
    ("how was your day", FAST),
    ("play despacito", FAST),
    ("what time is it", FAST),
    ("remind me to call mom", FAST),
    ("explain how tcp handshakes work", STRONG),
    ("debug this traceback for me", STRONG),
    ("compare postgres and mongodb for my app", STRONG),
    ("why does my regex keep failing", STRONG),
    ("design a database schema for billing", STRONG),
    ("write code to reverse a linked list", STRONG),
]

MEMORY_FACTS = [
    "Bassam is a Muslim.",
    "Bassam wants a 45-minute reminder before prayer time.",
    "Bassam's company BasKitana builds websites and AI agents.",
    "Bassam is learning Python, moving from Bronze to Silver tier.",
    "Bassam prefers Cursor over Claude for coding.",
    "Bassam's email address is Bassamo2007@gmail.com.",
]
MEMORY_CASES = [
    ("when is my prayer reminder", "prayer time"),
    ("what does my company do", "BasKitana"),
    ("what's my email", "email address"),
    ("how am i doing with python", "Python"),
]

# needs_action(): pure chat must NOT enter the tool loop; action-ish requests should.
TRIAGE_CASES = [
    ("hey", False),
    ("thanks man", False),
    ("how was your day", False),
    ("i'm tired today honestly", False),
    ("that's actually really funny", False),
    ("open youtube and remind me in 10 minutes to take a break", True),
    ("can you check my email real quick", True),
    ("put on some drake and turn the volume up", True),
    ("search for flights to dubai and note the cheapest one", True),
    ("set a timer for 20 minutes", True),
]


def _run_triage():
    rows = []
    if not smart or not hasattr(smart, "needs_action"):
        return rows
    for utt, exp in TRIAGE_CASES:
        got = smart.needs_action(utt)
        rows.append((got == exp, utt, exp, got))
    return rows


def _run_routing():
    rows = []
    for utt, exp in ROUTING_CASES:
        got = route(utt)
        rows.append((got == exp, utt, exp, got))
    return rows


def _run_route_model():
    rows = []
    if not smart:
        return rows
    for utt, exp in ROUTE_MODEL_CASES:
        got = smart.smart_route(utt, HEAVY_CUES_SAMPLE, FAST, STRONG)
        rows.append((got == exp, utt, exp, got))
    return rows


def _run_memory():
    rows = []
    if not smart:
        return rows
    for query, must_contain in MEMORY_CASES:
        top = smart.rank_facts(query, MEMORY_FACTS, k=2)
        ok = any(must_contain.lower() in f.lower() for f in top)
        rows.append((ok, query, f"top-2 contains '{must_contain}'", "; ".join(top)))
    return rows


def _report(name, rows):
    passed = sum(1 for r in rows if r[0])
    total = len(rows)
    print(f"\n=== {name}: {passed}/{total} ===")
    for ok, a, exp, got in rows:
        if VERBOSE or not ok:
            tag = "PASS" if ok else "FAIL"
            print(f"  {tag}  {a!r} -> {got}" + ("" if ok else f"  (expected {exp})"))
    return passed, total


if __name__ == "__main__":
    if smart is None:
        print(f"[warn] jarvis_smart import failed: {_smart_err} — running routing suite only")

    all_passed = all_total = 0
    for name, rows in (
        ("ROUTING", _run_routing()),
        ("ROUTE_MODEL", _run_route_model()),
        ("MEMORY", _run_memory()),
        ("TRIAGE", _run_triage()),
    ):
        if not rows:
            continue
        p, t = _report(name, rows)
        all_passed += p
        all_total += t

    rate = (all_passed / all_total) if all_total else 0.0
    print("\n" + "=" * 44)
    print(f"OVERALL: {all_passed}/{all_total} = {rate:.0%}  (threshold {THRESHOLD:.0%})")
    sys.exit(0 if rate >= THRESHOLD else 1)
