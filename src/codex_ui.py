"""Recognize Codex's native /new location picker across CLI versions."""
import re


CURRENT_LOCATIONS = ("Current checkout", "Use current Git worktree")


def new_location_prompt(screen: str) -> bool:
    text = " ".join(" ".join(screen.splitlines()[-35:]).split())
    return ("Where should the new conversation run?" in text
            and any(label in text for label in CURRENT_LOCATIONS))


def current_location_selected(screen: str) -> bool:
    return any(re.match(r"\s*[›❯]\s*(?:1[.)]\s*)?" + re.escape(label), line)
               for line in screen.splitlines()[-35:] for label in CURRENT_LOCATIONS)
