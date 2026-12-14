"""The desktop shell (desktop/main.js) must keep tool.json's "startup", or the window never signs in.

loadTool() builds the shell's config field by field. It dropped "startup", so startupUrl() opened "/" with no session and
the installed app said "You are not signed in. Run `yoraito-expenses open`" on every launch (Windows, 0.1.0-alpha.3).
main.js needs Electron to run, so this reads it as text.
"""

import json
import re
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"


def test_load_tool_keeps_the_startup_sign_in():
    tool = json.loads((DESKTOP / "tool.json").read_text(encoding="utf-8"))
    assert tool.get("startup", {}).get("type") == "login-code"
    main = (DESKTOP / "main.js").read_text(encoding="utf-8")
    body = re.search(r"function loadTool\(\) \{(.*?)\n\}", main, re.S)
    assert body, "loadTool() not found in desktop/main.js"
    assert re.search(r"\bstartup:\s*raw\.startup\b", body.group(1)), "loadTool() must return tool.json's startup"
    assert "tool.startup" in main  # what startupUrl() reads
