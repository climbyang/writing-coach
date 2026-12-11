from wcoach.redact import redact, restore, restore_obj

NAMES = {"Ali": "[CHILD]", "Sample Primary School": "[SCHOOL]", "Sample": "[X]"}


def test_redact_roundtrip_word_boundary():
    text = "Ali went to Sample Primary School with Alice in Australia. ali smiled."
    red, mapping = redact(text, NAMES)
    assert "Alice" in red and "Australia" in red
    assert "[CHILD] went to [SCHOOL]" in red
    assert "[CHILD] smiled" in red
    assert "Ali " not in red
    assert restore(red, mapping).startswith("Ali went to Sample Primary School")


def test_restore_obj_walks_nested_json():
    _, mapping = redact("Ali", NAMES)
    out = restore_obj({"a": ["hi [CHILD]"], "b": {"c": "[CHILD]!"}, "n": 3}, mapping)
    assert out == {"a": ["hi Ali"], "b": {"c": "Ali!"}, "n": 3}


def test_no_names_is_identity():
    assert redact("hello", {}) == ("hello", {})
