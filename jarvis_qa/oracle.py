"""
Routing oracle: replaces every action-handler in the REAL jarvis module with a
sentinel, so think_stream() runs its true branch order but nothing actually
opens/sends/kills/plays. Returns the route name a given utterance resolves to.
"""
from _loader import J
from unittest.mock import MagicMock

class _Exit(Exception): ...

# neutralize anything that could touch the OS / hardware / network
J.subprocess = MagicMock()
J.os._exit = lambda *a: (_ for _ in ()).throw(_Exit())
J.speak = lambda *a, **k: None
J.speak_guarded = lambda *a, **k: None
J.get_screenshot = lambda *a, **k: None
J.remember = lambda *a, **k: None

# anthropic client used by the inline "remember" branch
fake_msg = MagicMock()
fake_msg.content = [MagicMock(text="Bassam test durable fact")]
J.anthropic_client = MagicMock()
J.anthropic_client.messages.create.return_value = fake_msg

# context gate for remember/note — deterministic for routing tests
def _mock_command_intended(kind, user_input):
    tl = (user_input or "").lower()
    if kind == "remember":
        return any(p in tl for p in ["remember that", "remember this", "please remember"])
    if kind == "note":
        return any(p in tl for p in ["take a note", "note that", "i have an idea", "write down"])
    return True
J._command_intended = _mock_command_intended

def S(name):
    return lambda *a, **k: f"ROUTE:{name}"

# pure-ish helpers we KEEP real
#   parse_reminder, _email_keyword, route_model, is_vscode, handle_time(pure)
# everything that acts -> sentinel
for fn, route in {
    "stripe_summary": "stripe",
    "system_status": "system_status",
    "handle_power": "power",
    "handle_close": "close",
    "handle_web_search": "web_search",
    "handle_note": "note",
    "handle_email_link": "email_link",
    "handle_spotify": "spotify",
    "youtube_action": "youtube",
    "handle_open": "open",
    "handle_file": "file",
    "handle_email_send": "email_send",
    "handle_volume": "volume",
    "handle_media": "media",
    "handle_control": "control",
    "vision_answer": "screen_vision",
    "handle_claude_code": "claude_code",
    "handle_self_fix": "self_fix",
    "handle_agents": "agents",
    "handle_business_idea": "business_idea",
    "handle_time": "time",
    "execute_pending": "execute_pending",
    "schedule_reminder": "reminder_set",
}.items():
    setattr(J, fn, S(route))

# context-stream sentinels carry the data tag so read-email/inbox/scrape are distinct
def fake_swc(user_input, extra=None):
    if extra is None:
        return f"ROUTE:chat[{J.route_model(user_input)}]"
    head = extra.split("]")[0].lstrip("[")
    if head.startswith("Email from"): return "ROUTE:read_email"
    if head.startswith("Inbox"):      return "ROUTE:inbox"
    if head.startswith("Page"):       return "ROUTE:scrape"
    return f"ROUTE:context[{head}]"
J._stream_with_context = fake_swc
J._stream_with_screen = lambda user_input: "ROUTE:chat_screen[VISION]"

J.find_email = lambda *a, **k: {"subject": "s", "from": "f", "body": "b"}
J.get_emails = lambda *a, **k: "[inbox lines]"
J.scrape = lambda *a, **k: "page text"
J.pending_reminders = lambda *a, **k: []

def route(utterance):
    """Return the route a spoken utterance resolves to in production."""
    try:
        r = J.think_stream(utterance)
    except _Exit:
        return "restart"
    except Exception as e:
        return f"EXC:{type(e).__name__}:{e}"
    if isinstance(r, str):
        if r.startswith("ROUTE:"):
            return r[6:]
        if r == "":
            return "quiet"
        if r == "No pending reminders, Engineer Bassam.":
            return "list_reminders"
        if r.startswith("Got it, I'll remember"):
            return "remember"
        if r.startswith("When should I remind"):
            return "reminder_unparsed"
        if r.startswith("What should I remember"):
            return "remember_empty"
        # short inline string returns (cancelled, etc.)
        return "INLINE:" + r[:60]
    # generator (streamed chat) -> drain first token-less
    return "GEN(stream)"

if __name__ == "__main__":
    import sys
    print(route(" ".join(sys.argv[1:])))
