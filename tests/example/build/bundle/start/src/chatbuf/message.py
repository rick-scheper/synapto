"""One message in a conversation with a language model."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Message:
    role: str
    text: str
