"""Ctrl+Q asks before it throws away text typed into an editor (issue #61)."""
from textual.widgets import TextArea

from conftest import drive, folder, highlight, screen_name
from test_editors import FAMILY_PLUS


async def open_raw(pilot, app):
    app.open_person("lovelace-ada")
    await pilot.pause()
    await pilot.press("ctrl+e")
    await pilot.pause()


def test_ctrl_q_in_the_raw_pane_asks_before_quitting_when_text_was_typed(tmp_path):
    folder(tmp_path)

    async def script(pilot, app):
        await open_raw(pilot, app)
        area = app.screen.query_one("#area", TextArea)
        area.text = area.text + "  x-note: typed\n"
        await pilot.press("ctrl+q")
        await pilot.pause()
        asked = screen_name(app), app.is_running
        await pilot.press("ctrl+q")  # a second Ctrl+Q must not quit past the question
        await pilot.pause()
        still_asking = screen_name(app), app.is_running
        await pilot.press("n")
        await pilot.pause()
        kept = screen_name(app), app.is_running, "x-note: typed" in app.screen.query_one("#area", TextArea).text
        await pilot.press("ctrl+q", "y")
        await pilot.pause()
        return asked, still_asking, kept, app.is_running

    asked, still_asking, kept, running = drive(tmp_path, script, size=(100, 30))
    assert asked == ("Confirm", True) and still_asking == ("Confirm", True)
    assert kept == ("RawScreen", True, True)
    assert not running


def test_ctrl_q_in_the_bio_editor_asks_when_text_was_typed(tmp_path):
    folder(tmp_path, family=FAMILY_PLUS)

    async def script(pilot, app):
        app.open_person("other-person")
        await pilot.pause()
        await highlight(pilot, app, "bio")
        await pilot.press("enter")
        await pilot.pause()
        editor = screen_name(app)
        app.screen.query_one("#area", TextArea).text += "more\n"
        await pilot.press("ctrl+q")
        await pilot.pause()
        return editor, screen_name(app), app.is_running

    assert drive(tmp_path, script, size=(100, 30)) == ("LongTextEditor", "Confirm", True)


def test_ctrl_q_quits_at_once_when_nothing_was_typed(tmp_path):
    folder(tmp_path)

    async def script(pilot, app):
        await open_raw(pilot, app)
        await pilot.press("ctrl+q")
        await pilot.pause()
        return app.is_running

    assert drive(tmp_path, script, size=(100, 30)) is False
