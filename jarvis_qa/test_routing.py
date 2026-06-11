"""
Deterministic routing regression tests for Jarvis.

Unlike test_jarvis.py (which hits live APIs/hardware), this runs FULLY OFFLINE:
the _loader stubs every heavy dependency and oracle.py replaces every action
handler with a sentinel, so think_stream() executes its real branch order with
ZERO side effects (no mic, network, email, processes, or file writes).

Run:
    python jarvis_qa\test_routing.py        # plain runner, exits non-zero on failure
    pytest jarvis_qa\test_routing.py         # also works under pytest
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from oracle import J, route  # noqa: E402

# --- Pin non-deterministic / side-effecting bits so results don't depend on disk ---
# handle_memory_system runs for real inside think_stream; force it inert here.
J.handle_memory_system = lambda *a, **k: None
# Agent routing depends on which agent files exist on disk — pin a known roster.
J.list_agents = lambda: ["Researcher", "Writer", "Planner", "Critic"]

# (utterance, expected_route) — expected_route matches oracle.route() output.
CASES = [
    # --- control / lifecycle ---
    ("shut up",                                   "quiet"),
    ("be quiet jarvis",                           "quiet"),
    ("restart yourself",                          "restart"),
    ("fix yourself",                              "self_fix"),

    # --- time / status ---
    ("what time is it",                           "time"),
    ("what's the date today",                     "time"),
    ("system status",                             "system_status"),

    # --- media / music ---
    ("play jimmy cooks by drake",                 "spotify"),
    ("play some music",                           "spotify"),
    ("open youtube",                              "open"),

    # --- web / notes ---
    ("search the web for the price of bitcoin",   "web_search"),
    ("research quantum computing",                "web_search"),
    ("take a note that I want to learn rust",     "note"),

    # --- reminders ---
    ("remind me in 20 minutes to drink water",    "reminder_set"),
    ("what are my reminders",                     "list_reminders"),

    # --- power / windows ---
    ("lock the pc",                               "power"),
    ("close this tab",                            "close"),

    # --- email ---
    ("check my email",                            "inbox"),

    # --- money ---
    ("any sales today",                           "stripe"),

    # --- build / agents / business ---
    ("build me a todo list app",                  "claude_code"),
    ("ask my researcher to compare two laptops",  "agents"),

    # --- screen / vision ---
    ("what's on my screen",                       "screen_vision"),
]


def run_case(utterance, expected):
    got = route(utterance)
    return got == expected, got


def test_routing():
    """pytest entrypoint — asserts every case routes as expected."""
    failures = []
    for utterance, expected in CASES:
        ok, got = run_case(utterance, expected)
        if not ok:
            failures.append((utterance, expected, got))
    assert not failures, "Routing regressions:\n" + "\n".join(
        f"  {u!r}: expected {e}, got {g}" for u, e, g in failures
    )


def test_route_model_keeps_chat_on_haiku():
    """Ordinary chat must stay on the fast/cheap model; heavy cues escalate."""
    assert J.route_model("how was your day") == J.FAST_MODEL
    assert J.route_model("I have a test tomorrow") == J.FAST_MODEL
    assert J.route_model("write a function to reverse a string") == J.AGENT_MODEL
    assert J.route_model("design a database schema for billing") == J.AGENT_MODEL


if __name__ == "__main__":
    passed = failed = 0
    print("=== Jarvis routing oracle ===")
    for utterance, expected in CASES:
        ok, got = run_case(utterance, expected)
        if ok:
            passed += 1
            print(f"  PASS  {utterance!r:<48} -> {got}")
        else:
            failed += 1
            print(f"  FAIL  {utterance!r:<48} -> {got}  (expected {expected})")

    print("\n--- route_model ---")
    rm_cases = [
        ("how was your day", J.FAST_MODEL),
        ("write a function to reverse a string", J.AGENT_MODEL),
        ("design a database schema for billing", J.AGENT_MODEL),
    ]
    for text, exp in rm_cases:
        got = J.route_model(text)
        if got == exp:
            passed += 1
            print(f"  PASS  route_model({text!r:<40}) -> {got}")
        else:
            failed += 1
            print(f"  FAIL  route_model({text!r:<40}) -> {got}  (expected {exp})")

    print("\n" + "=" * 40)
    print(f"RESULTS: {passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
