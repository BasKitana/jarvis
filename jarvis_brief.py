"""Jarvis morning brief — run on a schedule. Reads date, unread email, and
today's focus out loud in Jarvis's voice. Standalone; reuses jarvis.py functions."""
import sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import importlib.util
spec = importlib.util.spec_from_file_location("jarvis", r"C:/Users/kitan/jarvis-public/jarvis-public\jarvis.py")
J = importlib.util.module_from_spec(spec)
spec.loader.exec_module(J)

from datetime import datetime

def build_brief():
    now = datetime.now()
    date_str = now.strftime("%A, %B %d")

    # Unread email
    try:
        emails = J.get_emails(count=8)
    except Exception as e:
        emails = f"(email unavailable: {e})"

    # Memory context for the focus line
    mem = J.memory_summary()

    prompt = (
        f"It's the morning of {date_str}. Write Engineer Bassam a SHORT spoken morning brief.\n"
        f"Unread email:\n{emails}\n\n"
        f"What you know about him:\n{mem}\n\n"
        "Format as natural speech, 4-6 sentences max: greet him with the day, "
        "give him the 2-3 emails that actually matter (skip junk), then ONE sharp focus "
        "for the day tied to his goals (better engineer, AI, making money). "
        "No markdown, no lists. Call him Engineer Bassam."
    )
    r = J.anthropic_client.messages.create(
        model=J.FAST_MODEL, max_tokens=300,
        messages=[{"role": "user", "content": prompt}]
    )
    return r.content[0].text

if __name__ == "__main__":
    brief = build_brief()
    print(brief)
    J.speak(brief)
