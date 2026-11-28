"""Make the bundled DeepSeek client support an explicit thinking switch.

Keeps the upstream source project untouched. Safe to run repeatedly.
"""

import sys
from pathlib import Path

root = Path(sys.argv[1])
settings = root / "app/config/settings.py"
provider = root / "app/providers/deepseek.py"

s = settings.read_text(encoding="utf-8")
if "deepseek_thinking_enabled" not in s:
    needle = '    deepseek_model: str = "deepseek-chat"\n'
    if needle not in s:
        raise SystemExit("settings.py: anchor not found")
    s = s.replace(
        needle,
        needle + "    deepseek_thinking_enabled: bool = False\n",
        1,
    )
    settings.write_text(s, encoding="utf-8")

marker = (
    '"thinking": {"type": "enabled" if self._settings.deepseek_thinking_enabled else "disabled"},'
)
p = provider.read_text(encoding="utf-8")
if marker not in p:
    needle = '            "max_tokens": max_tokens,\n'
    count = p.count(needle)
    if count != 2:
        raise SystemExit(f"deepseek.py: expected 2 payload anchors, got {count}")
    p = p.replace(needle, needle + "            " + marker + "\n")
    provider.write_text(p, encoding="utf-8")

print("thinking switch patch applied")
