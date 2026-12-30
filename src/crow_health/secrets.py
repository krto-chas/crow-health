"""Read secrets once at startup. Never accept credentials on the command line."""

import os
from pathlib import Path
from stat import S_ISREG


def secret(name: str) -> str | None:
    path = os.getenv(name + "_FILE")
    value = os.getenv(name)
    if path:
        if value:
            raise ValueError(f"Configure only one source for {name}")
        p = Path(path)
        mode = p.stat().st_mode
        if not S_ISREG(mode) or (os.name == "posix" and mode & 0o077):
            raise ValueError(f"Use a private regular file (0600) for {name}")
        value = p.read_text(encoding="utf-8").strip()
        if not value:
            raise ValueError(f"Empty secret file for {name}")
    if value and (not value.isascii() or not value.isprintable() or value != value.strip()):
        raise ValueError(f"Invalid secret for {name}")
    return value or None
