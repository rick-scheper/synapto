"""The messages of one conversation, oldest first."""

from chatbuf.message import Message


class History:
    def __init__(self) -> None:
        self.messages: list[Message] = []

    def add(self, role: str, text: str) -> None:
        self.messages.append(Message(role, text))

    @property
    def tokens(self) -> int:
        return sum(message.tokens for message in self.messages)

    def fit(self, budget: int) -> list[Message]:
        """The system message plus the most recent messages that fit in ``budget`` tokens."""
        has_system = bool(self.messages) and self.messages[0].role == "system"
        system = self.messages[:1] if has_system else []
        left = budget - sum(message.tokens for message in system)
        if left < 0:
            raise ValueError(f"the system message doesn't fit in {budget} tokens")

        recent: list[Message] = []
        for message in reversed(self.messages[len(system):]):
            if message.tokens > left:
                break
            recent.append(message)
            left -= message.tokens
        return system + recent[::-1]
