"""Small helpers for what is safe to show a user."""
import re

_PATH = re.compile(r"(?:[A-Za-z]:)?[\\/][^\s'\"]*[\\/][^\s'\"]+")


def friendly(e, limit=600) -> str:
    """An error message for the user: trimmed, with any server file paths removed."""
    s = str(e).strip()
    if "\n" in s:
        lines = [line.strip() for line in s.splitlines() if line.strip()]
        s = lines[-1] if lines else s
    clean = _PATH.sub("[file]", s)
    return clean[:limit]

