import pytest


def make(*messages):
    from chatbuf.history import History

    history = History()
    for role, text in messages:
        history.add(role, text)
    return history


def texts(messages):
    return [message.text for message in messages]


# Texts of 3 characters are 1 token each.
def test_everything_fits():
    history = make(("system", "sys"), ("user", "one"), ("assistant", "two"))
    assert texts(history.fit(10)) == ["sys", "one", "two"]


def test_drops_the_oldest_and_keeps_the_system_message():
    history = make(("system", "sys"), ("user", "one"), ("assistant", "two"), ("user", "six"))
    assert texts(history.fit(3)) == ["sys", "two", "six"]


def test_leaves_no_gap_when_a_large_message_does_not_fit():
    history = make(("user", "one"), ("assistant", "x" * 40), ("user", "six"))
    assert texts(history.fit(5)) == ["six"]


def test_system_message_over_budget_raises():
    history = make(("system", "x" * 40), ("user", "one"))
    with pytest.raises(ValueError):
        history.fit(5)


def test_history_itself_is_unchanged():
    history = make(("user", "one"), ("user", "two"))
    history.fit(1)
    assert texts(history.messages) == ["one", "two"]
