"""Actions that used to raise inside the app: the app exited and every staged edit was lost (issue #28, #29)."""
from textual import events
from textual.widgets import Label, TextArea

from conftest import FAMILY, drive, folder, highlight, screen_name
from test_editors import type_text

NO_COUPLE_RECORD = FAMILY.replace(
    'byron-george + milbanke-annabella:\n  events:\n    - {type: marriage, date: 1815-01-02, place: "Seaham, England"}\n',
    "",
)


async def open_person(pilot, app, pid):
    app.open_person(pid)
    await pilot.pause()


async def stage_something(pilot, app):
    app.session.stage("family.yml", app.session.staged["family.yml"].replace("sex: male", "sex: other"))
    await pilot.pause()


def test_saving_raw_text_that_would_break_the_file_shows_an_error_and_keeps_edits(tmp_path):
    folder(tmp_path)

    async def script(pilot, app):
        await stage_something(pilot, app)
        await open_person(pilot, app, "byron-george")
        await pilot.press("ctrl+e")
        await pilot.pause()
        app.screen.query_one("#area", TextArea).text = "  byron-george:\n    sex: male\n"
        await pilot.press("ctrl+s")
        await pilot.pause()
        error = str(app.screen.query_one("#raw-error", Label).content)
        return screen_name(app), app.is_running, app.session.changed, error

    name, running, changed, error = drive(tmp_path, script, size=(100, 30))
    assert (name, running, changed) == ("RawScreen", True, True)
    assert "Cannot save" in error


def test_raw_edit_of_a_couple_without_a_record_does_not_crash(tmp_path):
    folder(tmp_path, family=NO_COUPLE_RECORD)

    async def script(pilot, app):
        await stage_something(pilot, app)
        await open_person(pilot, app, "byron-george")
        await highlight(pilot, app, "Annabella")
        await pilot.press("ctrl+e")
        await pilot.pause()
        return screen_name(app), app.is_running, app.session.changed

    assert drive(tmp_path, script, size=(100, 30)) == ("PersonScreen", True, True)


def test_a_new_child_that_cannot_be_staged_does_not_crash(tmp_path):
    folder(tmp_path, family=FAMILY + "...\n")  # a document end marker: a record added after it is refused

    async def script(pilot, app):
        await stage_something(pilot, app)
        await open_person(pilot, app, "byron-george")
        await pilot.press("a")
        await pilot.pause()
        await type_text(pilot, "child")
        await pilot.press("enter")
        await pilot.pause()
        await highlight(pilot, app, "New person", selector="#people")
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, "Tom")
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("enter")  # the other parent: Annabella
        await pilot.pause()
        return app.is_running, screen_name(app), app.session.changed

    assert drive(tmp_path, script, size=(100, 30)) == (True, "PersonScreen", True)


def test_the_first_person_in_an_empty_family_folder_goes_into_a_new_file(tmp_path):
    folder(tmp_path, family=None, extra={"family/.keep": ""})

    async def script(pilot, app):
        await pilot.press("ctrl+n")
        await pilot.pause()
        await type_text(pilot, "Tom")
        await pilot.press("enter")
        await pilot.pause()
        return app.is_running, screen_name(app), sorted(app.session.staged)

    running, name, files = drive(tmp_path, script, size=(100, 30))
    assert running and name == "PersonScreen"
    assert files == ["family/people.yml"]


def test_two_quick_enters_in_the_child_picker_add_the_child_once_and_nobody_else(tmp_path):
    folder(tmp_path, family=FAMILY + "\ntom:\n  name: {given: Tom, surname: Smith}\naaron:\n  name: {given: Aaron, surname: Aardvark}\n")

    async def script(pilot, app):
        await open_person(pilot, app, "lovelace-ada")
        await pilot.press("a")
        await pilot.pause()
        await type_text(pilot, "child")
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, "tom")
        await pilot.pause()
        for _ in range(2):  # both queued before the list refills
            app.post_message(events.Key("enter", None))
        await pilot.pause()
        await pilot.pause()
        return app.session.staged["family.yml"]

    staged = drive(tmp_path, script, size=(100, 30))
    assert staged.count("parents: [lovelace-ada]") == 1
    tom, aaron = staged.split("\ntom:\n", 1)[1].split("\naaron:\n")
    assert "parents: [lovelace-ada]" in tom and "parents" not in aaron  # the second Enter picks nobody


def test_a_new_parent_that_cannot_be_linked_is_not_left_behind(tmp_path):
    folder(tmp_path, family=FAMILY + "\nkid:\n  name: {given: Kid, surname: Smith}\n  parents: {x: y}\n")

    async def script(pilot, app):
        await open_person(pilot, app, "kid")
        before = dict(app.session.staged)
        await pilot.press("a")
        await pilot.pause()
        await type_text(pilot, "parents")
        await highlight(pilot, app, "birth parents", selector="#fields")
        await pilot.press("enter")
        await pilot.pause()
        await highlight(pilot, app, "New person", selector="#people")
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, "Orphan")
        await pilot.press("enter")
        await pilot.pause()
        return app.is_running, app.session.staged == before, screen_name(app)

    assert drive(tmp_path, script, size=(100, 30)) == (True, True, "PersonScreen")


def test_adding_a_second_name_to_a_record_whose_name_is_text_does_not_crash(tmp_path):
    folder(tmp_path, family=FAMILY + "\nbob:\n  name: Bob\n")  # loads with E-RECORD-SHAPE

    async def script(pilot, app):
        await open_person(pilot, app, "bob")
        before = dict(app.session.staged)
        await pilot.press("a")
        await pilot.pause()
        await type_text(pilot, "also")
        await highlight(pilot, app, "name.also", selector="#fields")
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, "Rob")
        await pilot.press("enter")
        await pilot.pause()
        return app.is_running, app.session.staged == before

    assert drive(tmp_path, script, size=(100, 30)) == (True, True)


def test_a_bug_while_staging_keeps_the_session_and_what_was_staged(tmp_path, monkeypatch):
    folder(tmp_path)

    def boom(*args, **kwargs):
        raise RuntimeError("a bug in an edit")

    async def script(pilot, app):
        await stage_something(pilot, app)
        before = dict(app.session.staged)
        await open_person(pilot, app, "lovelace-ada")
        monkeypatch.setattr("cronicl.tui.screens.person.list_add", boom)
        await pilot.press("a")
        await pilot.pause()
        await type_text(pilot, "also")
        await highlight(pilot, app, "name.also", selector="#fields")
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, "Countess")
        await pilot.press("enter")
        await pilot.pause()
        told = " ".join(str(n.message) for n in app._notifications)
        return app.is_running, app.session.staged == before, "a bug in an edit" in told

    assert drive(tmp_path, script, size=(100, 30)) == (True, True, True)


def test_raw_text_that_nests_the_last_record_under_the_one_before_is_refused(tmp_path):
    folder(tmp_path)

    async def script(pilot, app):
        await open_person(pilot, app, "lovelace-ada")
        before = dict(app.session.staged)
        await pilot.press("ctrl+e")
        await pilot.pause()
        app.screen.query_one("#area", TextArea).text = "  lovelace-ada:\n    sex: male\n"
        await pilot.press("ctrl+s")
        await pilot.pause()
        error = str(app.screen.query_one("#raw-error", Label).content)
        return screen_name(app), app.session.staged == before, "lovelace-ada" in app.session.family.tree.people, error

    name, unchanged, still_there, error = drive(tmp_path, script, size=(100, 30))
    assert (name, unchanged, still_there) == ("RawScreen", True, True)
    assert "Cannot save" in error
