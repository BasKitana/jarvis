"""One-shot: copy Jarvis sources from parent install into this repo folder and patch paths."""
import os
import re
import shutil
from pathlib import Path

SRC = Path(os.environ.get("JARVIS_SRC", Path.home()))
ROOT = Path(__file__).resolve().parent.parent

COPY_FILES = [
    "jarvis.py",
    "jarvis_smart.py",
    "jarvis_telegram.py",
    "jarvis_console.py",
    "jarvis_chat_viewer.py",
    "jarvis_consolidate.py",
    "jarvis_maintenance.py",
    "jarvis_brief.py",
    "jarvis_trust_fix.py",
    "jarvis_selffix.bat",
    "jarvis_claude_task.bat",
    "jarvis_restart_helper.bat",
    "jarvis_watchdog.vbs",
    "jarvis_watchdog.ps1",
    "run_hidden.vbs",
    "jarvis_set_cartesia_key.ps1",
    "requirements.txt",
    "JARVIS.md",
]

COPY_DIRS = ["jarvis_qa"]


def patch_jarvis_py(text: str) -> str:
    insert = (
        "from pathlib import Path\n"
        "JARVIS_ROOT = Path(os.environ.get(\"JARVIS_ROOT\", Path.home())).resolve()\n"
        "OBSIDIAN_VAULT = Path(os.environ.get(\"OBSIDIAN_VAULT\", "
        "JARVIS_ROOT / \"Documents\" / \"Personal\" / \"KITANA\"))\n"
        "CLAUDE_PROJECT_DIR = Path(os.environ.get(\"CLAUDE_PROJECT_DIR\", "
        "JARVIS_ROOT / \"Documents\" / \"Coding\"))\n"
        "PYTHON_EXE = os.environ.get(\"JARVIS_PYTHON\", sys.executable)\n"
        "PYTHONW_EXE = os.environ.get(\"JARVIS_PYTHONW\", "
        "str(Path(sys.executable).parent / \"pythonw.exe\"))\n"
    )
    if "JARVIS_ROOT = Path" not in text:
        text = text.replace(
            "_load_keys_from_registry()\n\nimport anthropic",
            "_load_keys_from_registry()\n\n" + insert + "\nimport anthropic",
        )
    text = re.sub(
        r'r"C:\\Users\\kitan\\([^"]+)"',
        lambda m: f'str(JARVIS_ROOT / "{m.group(1).replace(chr(92), "/")}")',
        text,
    )
    text = text.replace('r"C:\\Users\\kitan"', "str(JARVIS_ROOT)")
    text = text.replace('"C:/Users/kitan"', "str(JARVIS_ROOT)")
  # CLAUDE_PROJECT_DIR defined at top — remove duplicate assignment if any
    text = re.sub(
        r"^CLAUDE_PROJECT_DIR = str\(JARVIS_ROOT / \"Documents/Coding\"\)\n",
        "",
        text,
        flags=re.M,
    )
    # FFMPEG: prefer PATH, optional env override
    text = text.replace(
        "FFMPEG_BIN = str(JARVIS_ROOT / "
        '"AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/ffmpeg-8.1.1-full_build/bin")',
        "FFMPEG_BIN = os.environ.get(\"FFMPEG_BIN\", \"\")",
    )
    text = text.replace(
        "os.environ[\"PATH\"] += \";\" + FFMPEG_BIN",
        "if FFMPEG_BIN:\n    os.environ[\"PATH\"] += \";\" + FFMPEG_BIN",
    )
    # VS Code path — env override
    text = re.sub(
        r'exe = str\(JARVIS_ROOT / "AppData/Local/Programs/Microsoft VS Code/Code.exe"\)',
        'exe = os.environ.get("VSCODE_EXE", "")',
        text,
    )
    text = text.replace(
        "JARVIS_NOTES = str(JARVIS_ROOT / \"Documents/Personal/KITANA/Jarvis Notes\")",
        "JARVIS_NOTES = str(OBSIDIAN_VAULT / \"Jarvis Notes\")",
    )
    text = re.sub(
        r"OBSIDIAN_VAULT = str\(JARVIS_ROOT / \"Documents/Personal/KITANA\"\)",
        "",
        text,
    )
    return text


def patch_small_py(text: str, jarvis_path: str) -> str:
    text = text.replace(r"C:\Users\kitan", str(ROOT).replace("\\", "/"))
    text = text.replace("C:/Users/kitan", str(ROOT).replace("\\", "/"))
    text = text.replace(
        r"C:\Users\kitan\jarvis.py",
        jarvis_path,
    )
    return text


def patch_bat(text: str) -> str:
    text = text.replace("C:\\Users\\kitan", "%USERPROFILE%")
    text = re.sub(
        r'"[^"]*python\.exe"',
        "python",
        text,
    )
    text = text.replace("cd /d %USERPROFILE%", f"cd /d \"{ROOT}\"")
    return text


def patch_vbs(text: str) -> str:
    return text.replace("C:\\Users\\kitan", str(ROOT).replace("\\", "\\\\"))


def main():
    for name in COPY_FILES:
        src = SRC / name
        if not src.is_file():
            print(f"skip missing {name}")
            continue
        dst = ROOT / name
        text = src.read_text(encoding="utf-8")
        if name == "jarvis.py":
            text = patch_jarvis_py(text)
        elif name.endswith(".bat"):
            text = patch_bat(text)
        elif name.endswith(".vbs"):
            text = patch_vbs(text)
        elif name.endswith(".py"):
            text = patch_small_py(text, str(ROOT / "jarvis.py"))
        dst.write_text(text, encoding="utf-8")
        print(f"copied {name}")

    for dname in COPY_DIRS:
        src_d = SRC / dname
        dst_d = ROOT / dname
        if dst_d.exists():
            shutil.rmtree(dst_d)
        shutil.copytree(src_d, dst_d)
        loader = dst_d / "_loader.py"
        if loader.is_file():
            t = loader.read_text(encoding="utf-8")
            t = t.replace(r"C:\Users\kitan\jarvis.py", str(ROOT / "jarvis.py").replace("\\", "/"))
            loader.write_text(t, encoding="utf-8")
        print(f"copied dir {dname}")

    # Launcher bats for this repo layout
    (ROOT / "start_jarvis.bat").write_text(
        "@echo off\n"
        "title Jarvis\n"
        f"cd /d \"{ROOT}\"\n"
        "python jarvis.py\n",
        encoding="utf-8",
    )
    (ROOT / "start_jarvis_telegram.bat").write_text(
        "@echo off\n"
        "title Jarvis Telegram Bridge\n"
        f"cd /d \"{ROOT}\"\n"
        "python jarvis_telegram.py\n",
        encoding="utf-8",
    )
    print("done ->", ROOT)


if __name__ == "__main__":
    main()
