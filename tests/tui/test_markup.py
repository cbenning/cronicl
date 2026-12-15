"""Text from the family is shown as typed, never read as Textual markup (issue #59: `[/b]` used to end the app)."""
from textual.widgets import Input

from conftest import FAMILY, drive, folder, highlight, option_texts, screen_name, texts
from test_editors import open_ada, type_text

BRACKETS = "[/b]"
MARKED = FAMILY + f"\ntom:\n  name: {{given: Tom, surname: '{BRACKETS}'}}\n  sex: male\n"


async def settle(pilot, app):
    await pilot.pause()
    assert app.export_screenshot()  # draws every widget on the screen; raises if one cannot be drawn


def test_a_free_choice_editor_shows_what_was_typed(tmp_path):
    folder(tmp_path)

    async def script(pilot, app):
        await open_ada(pilot, app, "place: London, England")
        app.screen.query_one("#typed", Input).value = BRACKETS
        await settle(pilot, app)
        return app.is_running, option_texts(app, "#choices")[0]

    running, first = drive(tmp_path, script, size=(100, 30))
    assert running and first == f'Use "{BRACKETS}"'


def test_a_person_named_with_brackets_opens_and_can_be_removed_from(tmp_path):
    folder(tmp_path, family=MARKED)

    async def script(pilot, app):
        app.open_person("tom")
        await settle(pilot, app)
        head = texts(app)
        await highlight(pilot, app, "surname")
        await pilot.press("d")
        await settle(pilot, app)
        return app.is_running, screen_name(app), head, texts(app)

    running, name, head, confirm = drive(tmp_path, script, size=(100, 30))
    assert running and name == "Confirm"
    assert BRACKETS in head and BRACKETS in confirm


def test_the_added_label_shows_a_name_with_brackets(tmp_path):
    folder(tmp_path, family=MARKED)

    async def script(pilot, app):
        app.open_person("lovelace-ada")
        await pilot.pause()
        await pilot.press("a")
        await pilot.pause()
        await type_text(pilot, "child")
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, "tom")
        await pilot.press("enter")
        await settle(pilot, app)
        return app.is_running, texts(app)

    running, shown = drive(tmp_path, script, size=(100, 30))
    assert running and f"Added: Tom {BRACKETS}" in shown


def test_a_custom_field_name_with_brackets_is_shown_in_the_editor_title(tmp_path):
    folder(tmp_path)

    async def script(pilot, app):
        app.open_person("lovelace-ada")
        await pilot.pause()
        app.screen._custom_key(f"x-{BRACKETS}", "lovelace-ada", "family.yml")
        await settle(pilot, app)
        return app.is_running, screen_name(app), texts(app)

    running, name, shown = drive(tmp_path, script, size=(100, 30))
    assert running and name == "TextEditor" and f"x-{BRACKETS}" in shown


def test_a_message_with_brackets_is_shown_as_it_is(tmp_path):
    folder(tmp_path)

    async def script(pilot, app):
        app.notify(f"No one called {BRACKETS}", severity="warning")
        await settle(pilot, app)
        return app.is_running

    assert drive(tmp_path, script, size=(100, 30))
