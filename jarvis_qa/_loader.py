"""
Loads the REAL jarvis.py with heavy/dangerous deps stubbed so we can test the
actual routing + parsing logic without a mic, network, browser, or API keys.
Nothing that touches the OS, network, email, or processes is allowed to fire.
"""
import os, sys, types
from unittest.mock import MagicMock

# ---- stub heavy 3rd-party imports so `import jarvis` succeeds offline ----
def _mod(name):
    m = types.ModuleType(name)
    sys.modules[name] = m
    return m

# anthropic
anthropic = _mod("anthropic")
anthropic.Anthropic = MagicMock(name="Anthropic")
# httpx (stub so no accidental network)
httpx = _mod("httpx")
httpx.get = MagicMock(side_effect=AssertionError("NETWORK CALL httpx.get during test"))
httpx.post = MagicMock(side_effect=AssertionError("NETWORK CALL httpx.post during test"))
httpx.put = MagicMock(side_effect=AssertionError("NETWORK CALL httpx.put during test"))
httpx.TimeoutException = type("TimeoutException", (Exception,), {})
httpx.TransportError = type("TransportError", (Exception,), {})
httpx.Timeout = lambda *a, **k: None
# pygame
pygame = _mod("pygame")
pygame.mixer = MagicMock()
# speech_recognition
sr = _mod("speech_recognition")
sr.Recognizer = MagicMock()
sr.Microphone = MagicMock()
# PIL + PIL.ImageGrab
PIL = _mod("PIL")
ImageGrab = _mod("PIL.ImageGrab")
ImageGrab.grab = MagicMock(side_effect=AssertionError("ImageGrab.grab during test"))
PIL.ImageGrab = ImageGrab
# (TTS is Cartesia via httpx — no elevenlabs import in jarvis.py)

os.environ["JARVIS_IN_ORACLE"] = "1"
import importlib.util
spec = importlib.util.spec_from_file_location("jarvis", r"C:/Users/kitan/jarvis-public/jarvis.py")
J = importlib.util.module_from_spec(spec)
spec.loader.exec_module(J)
