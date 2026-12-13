from perspective_meetings.commands import Command


def test_palette_searches_title_alias_and_shortcut():
    command = Command("Join Meeting", "&Join Meeting", lambda: None, "Ctrl+J", "launch open")
    assert command.matches("join")
    assert command.matches("launch ctrl+j")
    assert not command.matches("delete")
