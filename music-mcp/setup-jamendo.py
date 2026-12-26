"""Store a developer client ID locally without putting it in command history."""

import getpass
import os
import re
from pathlib import Path

target = Path(__file__).resolve().parent / "secrets" / "jamendo"
target.parent.mkdir(exist_ok=True)
value = getpass.getpass("Jamendo Client ID (hidden): ").strip()
if not re.fullmatch("[a-zA-Z0-9_-]{1,128}", value):
    raise SystemExit("Expected only the Client ID")
with os.fdopen(
    os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
) as output:
    output.write(value)
print("Saved. Restart start-music.cmd --dedicated to enable Jamendo search.")
