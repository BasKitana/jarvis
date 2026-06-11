"""
jarvis_smart.py — the optional "smarter brain" layer for Jarvis.

ADDITIVE + SAFE BY DESIGN. jarvis.py imports this defensively (try/except) and every
integration wraps these calls so that ANY failure falls back to Jarvis's original
behavior. This module therefore cannot brick the running assistant.

It uses ONLY the standard library plus whatever Anthropic client jarvis.py hands in,
so importing it never pulls a new heavy dependency.

Capabilities
------------
1. smart_route()  — picks the strong model for genuinely hard requests using more than
                    a hardcoded phrase list (no extra API call, pure heuristic).
2. rank_facts()   — relevance-ranked memory retrieval (dependency-free) so only the facts
                    that matter to the current request go into the prompt.
3. deepgram_url() — STT keyword boosting (his name, apps, contacts, playlists) for fewer
                    misrecognitions like "Skippi"/"versus code".
4. TOOLS / run_tools() — an Anthropic tool-use (function-calling) loop so the model can
                    DECIDE and CHAIN actions for novel/compound requests. jarvis.py owns
                    the actual tool implementations (passed in as `dispatch`), which keeps
                    all the side-effecting logic — and its safety gates — in jarvis.py.
"""
import re
import difflib
import urllib.parse

# ---------------------------------------------------------------------------
# 1. Smarter model routing (no extra API call)
# ---------------------------------------------------------------------------
_REASON_STARTS = (
    "explain", "analyze", "analyse", "compare", "design", "debug", "optimize", "optimise",
    "refactor", "evaluate", "calculate", "prove", "derive", "summarize", "summarise",
    "implement", "architect", "troubleshoot", "diagnose", "review", "plan",
)
_REASON_PHRASES = (
    "how do i", "how does", "how would i", "how can i", "why does", "why is", "why do",
    "what's the best way", "whats the best way", "what is the best way", "walk me through",
    "step by step", "pros and cons", "trade-offs", "tradeoffs", "root cause", "figure out",
    "help me understand", "break down", "deep dive",
)
_CODEY = (
    "function", "variable", "algorithm", "regex", "stack trace", "traceback", "exception",
    "class ", "api ", "endpoint", "database", "schema", "compile", "syntax error", "async",
    "thread", "leetcode", "big o", "time complexity", "data structure",
)


def smart_route(text, heavy_cues, fast_model, agent_model):
    """Return agent_model for genuinely hard work, else fast_model. Conservative on purpose
    so ordinary chat stays cheap. Never raises for normal input."""
    tl = (text or "").lower().strip()
    if not tl:
        return fast_model
    for c in heavy_cues:              # keep the existing hardcoded cues as a floor
        if c in tl:
            return agent_model
    words = tl.split()
    first = words[0] if words else ""
    if first in _REASON_STARTS:
        return agent_model
    if any(p in tl for p in _REASON_PHRASES):
        return agent_model
    if any(c in tl for c in _CODEY):
        return agent_model
    # long, multi-clause requests usually need reasoning
    if len(words) >= 28 and ("?" in tl or " because " in tl or " so that " in tl or "," in tl):
        return agent_model
    return fast_model


# ---------------------------------------------------------------------------
# 2. Relevance-ranked memory retrieval (dependency-free)
# ---------------------------------------------------------------------------
_STOP = set(
    "the a an of to in on for and or but with my me i you he she it they we is are was were "
    "be been being this that these those his her their our your at by from as do does did have "
    "has had will would can could should about into out up down over".split()
)


def _toks(s):
    return [w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in _STOP and len(w) > 2]


def rank_facts(query, facts, k=25):
    """Return up to k facts most relevant to `query`, in chronological order. With no query
    (or no overlap) it falls back to the most recent k — i.e. never worse than the old dump."""
    facts = list(facts)
    if not query or not facts:
        return facts[-k:]
    q = set(_toks(query))
    if not q:
        return facts[-k:]
    scored = []
    for i, f in enumerate(facts):
        ft = set(_toks(f))
        overlap = len(q & ft)
        ratio = difflib.SequenceMatcher(None, query.lower(), (f or "").lower()).ratio()
        score = overlap * 2 + ratio + i * 0.001   # tiny recency tiebreak
        scored.append((score, i, f))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    top = scored[:k]
    top.sort(key=lambda x: x[1])                   # restore chronological order for readability
    return [f for _, _, f in top]


# ---------------------------------------------------------------------------
# 3. STT keyword boosting (Deepgram nova-2 `keywords`)
# ---------------------------------------------------------------------------
KEYTERMS = [
    "Jarvis", "Bassam", "Engineer Bassam", "BasKitana", "Kitana", "Mayar", "Zaina",
    "Spotify", "YouTube", "Obsidian", "Telegram", "Claude", "Cursor", "Deepgram",
    "Stripe", "Gmail", "VS Code", "Wispr",
]


def deepgram_url(base_url, terms=None):
    """Append Deepgram keyword-boost params to the listen URL. Unknown/extra query params are
    ignored by Deepgram, and `keywords` is valid on nova-2, so this is non-breaking."""
    terms = terms if terms is not None else KEYTERMS
    parts = ["keywords=" + urllib.parse.quote(f"{t}:2") for t in terms if t]
    if not parts:
        return base_url
    sep = "&" if "?" in base_url else "?"
    return base_url + sep + "&".join(parts)


# ---------------------------------------------------------------------------
# 4. Tool-use (function-calling) loop
# ---------------------------------------------------------------------------
# Schemas only. jarvis.py supplies `dispatch` = {tool_name: callable(**input) -> str},
# so every real action (and its safety gating) stays in jarvis.py.
TOOLS = [
    {"name": "open_app", "description": "Open/launch a website or application by name (e.g. 'youtube', 'spotify', 'vs code').",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "close_app", "description": "Close a window, tab, or application by name (e.g. 'chrome', 'this tab').",
     "input_schema": {"type": "object", "properties": {"target": {"type": "string"}}, "required": ["target"]}},
    {"name": "play_music", "description": "Play music on Spotify: a song, artist, playlist, or 'liked songs'.",
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "control_media", "description": "Control playback. action one of: pause, resume, next, previous, skip.",
     "input_schema": {"type": "object", "properties": {"action": {"type": "string"}}, "required": ["action"]}},
    {"name": "set_volume", "description": "Set system volume. level is 0-100, or 'up'/'down'/'mute'/'max'.",
     "input_schema": {"type": "object", "properties": {"level": {"type": "string"}}, "required": ["level"]}},
    {"name": "web_search", "description": "Search the live web and report what was found.",
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "read_screen", "description": "Look at Bassam's screen and answer a question about what's shown.",
     "input_schema": {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]}},
    {"name": "set_reminder", "description": "Set a reminder. when e.g. 'in 20 minutes', 'at 7 pm', 'tomorrow'.",
     "input_schema": {"type": "object", "properties": {"when": {"type": "string"}, "message": {"type": "string"}}, "required": ["when", "message"]}},
    {"name": "take_note", "description": "Save an idea/note to Bassam's Obsidian Random Ideas.",
     "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "run_agent", "description": "Delegate a task to a specialist agent (Researcher, Writer, Planner, Critic, etc.).",
     "input_schema": {"type": "object", "properties": {"agent": {"type": "string"}, "task": {"type": "string"}}, "required": ["agent", "task"]}},
    {"name": "draft_email", "description": "Draft an email (STAGED — Bassam still has to confirm before it sends).",
     "input_schema": {"type": "object", "properties": {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}}, "required": ["to", "body"]}},
    {"name": "get_time", "description": "Get the current time/date.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "system_status", "description": "Report CPU/RAM/battery system status.",
     "input_schema": {"type": "object", "properties": {}}},
]


def _block_type(b):
    return getattr(b, "type", None)


# Multi-word / anchored phrases that suggest a real command (not casual chat).
# Bare substrings like "check " or "set " were firing on normal conversation and
# shoved everything into the expensive tool loop — that felt like Jarvis was broken.
_ACTION_PHRASES = (
    "open ", "close ", "play ", "pause", "skip", "next song", "previous song",
    "volume up", "volume down", "turn the volume", "turn volume", "mute", "unmute",
    "search the", "search for", "search online", "web search", "look it up", "look that up",
    "look up ", "google ", "remind me", "set a reminder", "set a timer", "set an alarm",
    "take a note", "write down", "write this down", "check my email", "check email",
    "read my email", "send an email", "send email", "draft an email", "email myself",
    "what time", "system status", "cpu usage", "ram usage", "battery level",
    "launch ", "put on ", "put on some", "on my screen", "on the screen", "what's on my screen",
    "whats on my screen", "look at my screen", "read my screen",
    "lock the", "shut down", "shut off", "log off", "log out",
    "and then ", "after that ", "ask my researcher", "ask my writer", "ask my planner",
    "ask my critic", "run agent", "build me ", "take control",
)


def needs_action(text):
    """Cheap, zero-API triage: does this message plausibly ask Jarvis to DO something?
    False -> pure chat, stream it normally (fast + cheap). True -> worth the tool loop.
    Conservative on purpose: a missed action still gets a sensible chat answer, but
    chat misrouted into the tool loop costs latency + money on every message."""
    tl = (text or "").lower().strip()
    if not tl:
        return False
    if len(tl.split()) <= 2:          # "hey", "thanks", "you there" — never tools
        return False
    return any(p in tl for p in _ACTION_PHRASES)


def run_tools(client, model, system, user_text, dispatch, max_steps=5, fallback_model=None,
              history=None):
    """Run an Anthropic tool-use loop. Returns the model's final spoken text.

    client       : anthropic.Anthropic
    model        : model id to drive the loop
    system       : system prompt string
    user_text    : the user's request
    dispatch     : {tool_name: callable(**input) -> str}  (jarvis.py owns these)
    fallback_model: optional model used if the primary errors
    history      : optional list of prior {role, content} text turns for context
    """
    messages = []
    for m in (history or []):
        if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str):
            messages.append({"role": m["role"], "content": m["content"]})
    messages.append({"role": "user", "content": user_text})
    last_text = ""
    for _ in range(max_steps):
        try:
            resp = client.messages.create(
                model=model, max_tokens=1024, system=system, tools=TOOLS, messages=messages)
        except Exception:
            if not fallback_model:
                raise
            resp = client.messages.create(
                model=fallback_model, max_tokens=1024, system=system, tools=TOOLS, messages=messages)

        text_parts = [getattr(b, "text", "") for b in resp.content if _block_type(b) == "text"]
        if any(t.strip() for t in text_parts):
            last_text = " ".join(t.strip() for t in text_parts if t.strip())

        tool_uses = [b for b in resp.content if _block_type(b) == "tool_use"]
        if getattr(resp, "stop_reason", None) != "tool_use" or not tool_uses:
            return last_text

        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for tu in tool_uses:
            fn = dispatch.get(tu.name)
            try:
                out = fn(**(tu.input or {})) if fn else f"(no tool named {tu.name})"
            except Exception as e:
                out = f"(tool {tu.name} failed: {e})"
            results.append({"type": "tool_result", "tool_use_id": tu.id, "content": str(out)[:1500]})
        messages.append({"role": "user", "content": results})
    return last_text or ""
