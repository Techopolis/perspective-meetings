"""Shared command metadata for the menu bar and command palette."""

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Command:
    title: str
    label: str
    handler: Callable[[], None]
    shortcut: str = ""
    aliases: str = ""
    reason: Callable[[], str] = lambda: ""

    def matches(self, query: str) -> bool:
        text = f"{self.title} {self.shortcut} {self.aliases}".casefold()
        return all(term in text for term in query.casefold().split())
