"""Sources, citations and attached media in the TUI: staging a plan, the sources screens, and the person-screen flows."""
import pytest

from conftest import FAMILY, drive, folder, highlight, option_texts, screen_name, texts
from cronicl.core.sourceedit import plan_attach, plan_source_add
from cronicl.tui import evidence
from cronicl.tui.evidence import workspace
from cronicl.tui.session import Session, Unreadable
from test_editors import type_text

SITE4 = "title: T\nschema_version: 4\n"
SOURCES = """\
census-1851:
  title: 1851 census, Seaham
  author: Registrar General
  files: [sources/census.pdf]
  links: [https://example.org/census]
"""
FAMILY4 = FAMILY.replace(
    "  birth: {date: 1815-12-10, place: \"London, England\"}\n  death: 1852-11-27\n",
    "  birth: {date: 1815-12-10, place: \"London, England\", cite: [{source: census-1851, page: p. 4}]}\n  death: 1852-11-27\n",
)


def with_sources(tmp_path, family=FAMILY, site=SITE4):
    folder(tmp_path, family=family, site=site, extra={"sources.yml": SOURCES})
    (tmp_path / "media" / "sources").mkdir(parents=True)
    (tmp_path / "media" / "sources" / "census.pdf").write_bytes(b"%PDF census")
    return tmp_path


def scan(tmp_path, name="scan.pdf", data=b"%PDF scan"):
    path = tmp_path / "elsewhere" / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    return path


# ---- the session --------------------------------------------------------------------------------------------------
def test_a_staged_plan_changes_sources_yml_the_family_and_the_diff_but_not_the_disk(tmp_path):
    folder(tmp_path)
    session = Session(tmp_path)
    plan = plan_source_add(workspace(session), "Parish register", links=["https://example.org/p"])
    session.stage_plan(plan.changes)
    assert "parish-register" in session.family.tree.sources
    assert session.family.tree.schema_version == 4
    assert not (tmp_path / "sources.yml").exists()
    names = {d.name for d in session.diff()}
    assert names == {"site.yml", "sources.yml"}
    session.commit()
    assert "parish-register:" in (tmp_path / "sources.yml").read_text() and "schema_version: 4" in (tmp_path / "site.yml").read_text()
    assert not session.changed


def test_a_file_waiting_to_be_copied_is_not_reported_missing_and_is_written_on_commit(tmp_path):
    with_sources(tmp_path)
    session = Session(tmp_path)
    doc = scan(tmp_path)
    session.stage_plan(plan_attach(workspace(session), "lovelace-ada.birth", str(doc)).changes)
    assert not [i for i in session.family.issues if "scan.pdf" in i.message]
    assert session.pending(tmp_path / "media" / "lovelace-ada" / "scan.pdf") == b"%PDF scan"
    (diff,) = [d for d in session.diff() if d.name.startswith("media/")]
    assert diff.text.startswith("+++ b/media/lovelace-ada/scan.pdf") and "new file" in diff.text
    session.commit()
    assert (tmp_path / "media" / "lovelace-ada" / "scan.pdf").read_bytes() == b"%PDF scan"
    assert not session.changed and not [i for i in session.family.issues if "scan.pdf" in i.message]


def test_a_second_plan_sees_what_the_first_staged(tmp_path):
    with_sources(tmp_path)
    session = Session(tmp_path)
    doc = scan(tmp_path)
    session.stage_plan(plan_attach(workspace(session), "lovelace-ada.birth", str(doc)).changes)
    other = scan(tmp_path, "other.pdf", b"different bytes")  # a different file under the same name in media/
    other.rename(other.with_name("scan.pdf"))
    session.stage_plan(plan_attach(workspace(session), "lovelace-ada.death", str(other.with_name("scan.pdf"))).changes)
    assert session.pending(tmp_path / "media" / "lovelace-ada" / "scan-2.pdf") == b"different bytes"
    text = session.staged["family.yml"]
    assert "scan.pdf" in text and "scan-2.pdf" in text


def test_discard_drops_staged_sources_and_documents(tmp_path):
    with_sources(tmp_path)
    session = Session(tmp_path)
    before = (tmp_path / "sources.yml").read_text()
    session.stage_plan(plan_attach(workspace(session), "lovelace-ada", str(scan(tmp_path))).changes)
    session.stage_plan(plan_source_add(workspace(session), "Another").changes)
    assert session.changed
    session.discard()
    assert not session.changed and not session.blobs and session.extra["sources.yml"] == before


def test_unreadable_staged_text_is_refused(tmp_path):
    with_sources(tmp_path)
    session = Session(tmp_path)
    with pytest.raises(Unreadable):
        session.stage_plan({tmp_path / "sources.yml": "a: [unclosed\n"})
    assert not session.changed


def test_restore_puts_back_staged_documents(tmp_path):
    with_sources(tmp_path)
    session = Session(tmp_path)
    before = session.snapshot()
    session.stage_plan(plan_attach(workspace(session), "lovelace-ada", str(scan(tmp_path))).changes)
    session.restore(before)
    assert not session.changed


def test_an_added_file_changed_on_disk_meanwhile_blocks_the_write(tmp_path):
    from cronicl.tui.session import DiskChanged

    with_sources(tmp_path)
    session = Session(tmp_path)
    session.stage_plan(plan_attach(workspace(session), "lovelace-ada", str(scan(tmp_path))).changes)
    target = tmp_path / "media" / "lovelace-ada" / "scan.pdf"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"someone else")
    with pytest.raises(DiskChanged):
        session.commit()
    assert target.read_bytes() == b"someone else"


# ---- the sources screens ------------------------------------------------------------------------------------------
def test_f3_lists_the_sources_with_their_citations(tmp_path):
    with_sources(tmp_path, family=FAMILY4)

    async def script(pilot, app):
        await pilot.press("f3")
        await pilot.pause()
        return screen_name(app), option_texts(app, "#source-list")

    name, rows = drive(tmp_path, script)
    assert name == "SourcesScreen" and len(rows) == 1
    assert "census-1851" in rows[0] and "1851 census, Seaham" in rows[0] and "1 citation" in rows[0]


def test_a_source_shows_its_fields_and_what_cites_it_and_enter_on_a_citation_opens_the_person(tmp_path):
    with_sources(tmp_path, family=FAMILY4)

    async def script(pilot, app):
        await pilot.press("f3")
        await pilot.press("enter")
        await pilot.pause()
        shown = (screen_name(app), "\n".join(option_texts(app, "#source-record")))
        await highlight(pilot, app, "lovelace-ada.birth", "#source-record")
        await pilot.press("enter")
        await pilot.pause()
        return shown, screen_name(app), app.screen.pid

    (name, rows), opened, pid = drive(tmp_path, script)
    assert name == "SourceScreen"
    for expected in ("title: 1851 census, Seaham", "author: Registrar General", "Cited by", "lovelace-ada.birth", "p. 4"):
        assert expected in rows
    assert opened == "PersonScreen" and pid == "lovelace-ada"


def test_a_source_field_is_edited_and_removed(tmp_path):
    with_sources(tmp_path)

    async def script(pilot, app):
        app.open_source("census-1851")
        await pilot.pause()
        await highlight(pilot, app, "author", "#source-record")
        await pilot.press("enter")
        await pilot.pause()
        for _ in range(len("Registrar General")):
            await pilot.press("backspace")
        await type_text(pilot, "Clerk")
        await pilot.press("enter")
        await pilot.pause()
        edited = app.session.extra["sources.yml"]
        await highlight(pilot, app, "author", "#source-record")
        await pilot.press("d")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        return edited, app.session.extra["sources.yml"]

    edited, removed = drive(tmp_path, script)
    assert "author: Clerk" in edited
    assert "author" not in removed and "title: 1851 census, Seaham" in removed


def test_a_link_is_added_to_a_source_with_a(tmp_path):
    with_sources(tmp_path)

    async def script(pilot, app):
        app.open_source("census-1851")
        await pilot.pause()
        await pilot.press("a")
        await pilot.pause()
        await pilot.press("enter")  # "file or link", the first choice
        await pilot.pause()
        await type_text(pilot, "https://example.org/other")
        await pilot.press("enter")
        await pilot.pause()
        return app.session.extra["sources.yml"]

    assert "https://example.org/other" in drive(tmp_path, script)


def test_a_new_source_from_the_list_is_staged_and_opened(tmp_path):
    folder(tmp_path)

    async def script(pilot, app):
        await pilot.press("f3")
        await pilot.press("n")
        await pilot.pause()
        await type_text(pilot, "Parish register")
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("enter")  # no file or address
        await pilot.pause()
        return screen_name(app), app.session.extra["sources.yml"], app.session.extra["site.yml"]

    name, sources, site = drive(tmp_path, script)
    assert name == "SourceScreen" and "parish-register:" in sources and "schema_version: 4" in site


def test_o_opens_the_first_file_of_a_source_and_says_when_there_is_none(tmp_path, monkeypatch):
    with_sources(tmp_path)
    opened = []
    monkeypatch.setattr(evidence, "open_externally", lambda target: opened.append(target))

    async def script(pilot, app):
        app.open_source("census-1851")
        await pilot.pause()
        await pilot.press("o")
        await pilot.pause()

    drive(tmp_path, script)
    assert opened == [str(tmp_path / "media" / "sources" / "census.pdf")]


# ---- citing and attaching from a person ---------------------------------------------------------------------------
def person_with_cursor(pilot, app, row):
    async def go():
        app.open_person("lovelace-ada")
        await pilot.pause()
        await highlight(pilot, app, row)

    return go()


def test_the_palette_offers_a_citation_only_on_a_fact(tmp_path):
    with_sources(tmp_path)

    async def script(pilot, app):
        out = []
        for row in ("birth:", "sex"):
            app.open_person("lovelace-ada")
            await pilot.pause()
            await highlight(pilot, app, row)
            await pilot.press("a")
            await pilot.pause()
            out.append("\n".join(option_texts(app, "#fields")))
            await pilot.press("escape")
            await pilot.press("escape")
            await pilot.pause()
        return out

    on_birth, on_sex = drive(tmp_path, script)
    assert "cite a source" in on_birth and "attach a file or link" in on_birth
    assert "cite a source" not in on_sex and "attach a file or link" in on_sex


def test_a_fact_cites_an_existing_source_with_a_page(tmp_path):
    with_sources(tmp_path)

    async def script(pilot, app):
        await person_with_cursor(pilot, app, "birth:")
        await pilot.press("a")
        await pilot.pause()
        await type_text(pilot, "cite a")
        await pilot.press("enter")
        await pilot.pause()
        picker = screen_name(app)
        await pilot.press("enter")  # census-1851 is the first row
        await pilot.pause()
        await type_text(pilot, "p. 9")
        await pilot.press("enter")
        await pilot.pause()
        return picker, screen_name(app), app.session.staged["family.yml"]

    picker, after, text = drive(tmp_path, script)
    assert picker == "SourcePicker" and after == "PersonScreen"
    assert "source: census-1851" in text and "p. 9" in text


def test_a_fact_cites_a_new_source_made_on_the_spot_with_a_file(tmp_path):
    with_sources(tmp_path)
    doc = scan(tmp_path, "baptism.pdf")

    async def script(pilot, app):
        await person_with_cursor(pilot, app, "birth:")
        await pilot.press("a")
        await pilot.pause()
        await type_text(pilot, "cite a")
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("end")  # the last row is "New source…"
        await pilot.press("down")
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, "Baptism record")
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, str(doc))
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, "no. 12")
        await pilot.press("enter")
        await pilot.pause()
        return app.session.staged["family.yml"], app.session.extra["sources.yml"], dict(app.session.blobs)

    family, sources, blobs = drive(tmp_path, script)
    assert "source: baptism-record" in family and "no. 12" in family
    assert "baptism-record:" in sources and "sources/baptism-record.pdf" in sources
    assert blobs == {"media/sources/baptism-record.pdf": b"%PDF scan"}


def test_a_refused_citation_is_explained_and_stages_nothing(tmp_path):
    with_sources(tmp_path, site="title: T\nschema_version: 99\n")

    async def script(pilot, app):
        notes = []
        app.notify = lambda message, **kw: notes.append(message)
        await person_with_cursor(pilot, app, "birth:")
        await pilot.press("a")
        await pilot.pause()
        await type_text(pilot, "attach")
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, "https://example.org/x")
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        return notes, app.session.changed

    notes, changed = drive(tmp_path, script)
    assert changed is False and notes and "schema_version" in notes[-1]


def test_a_file_is_attached_to_a_fact_and_copied_only_on_write(tmp_path):
    with_sources(tmp_path)
    doc = scan(tmp_path)

    async def script(pilot, app):
        await person_with_cursor(pilot, app, "birth:")
        await pilot.press("a")
        await pilot.pause()
        await type_text(pilot, "attach")
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, str(doc))
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, "Birth scan")
        await pilot.press("enter")
        await pilot.pause()
        staged = (app.session.staged["family.yml"], dict(app.session.blobs), screen_name(app))
        on_disk = (tmp_path / "media" / "lovelace-ada" / "scan.pdf").exists()
        app.session.commit()
        return staged, on_disk, (tmp_path / "media" / "lovelace-ada" / "scan.pdf").exists()

    (text, blobs, name), before, after = drive(tmp_path, script)
    assert name == "PersonScreen" and "lovelace-ada/scan.pdf" in text and "Birth scan" in text
    assert list(blobs) == ["media/lovelace-ada/scan.pdf"] and before is False and after is True


def test_a_web_link_is_attached_to_the_record_from_a_non_fact_line(tmp_path):
    with_sources(tmp_path)

    async def script(pilot, app):
        await person_with_cursor(pilot, app, "sex")
        await pilot.press("a")
        await pilot.pause()
        await type_text(pilot, "attach")
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, "https://example.org/ada")
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        return app.session.staged["family.yml"]

    text = drive(tmp_path, script)
    assert "https://example.org/ada" in text


def test_o_opens_an_attached_file_and_a_cited_source(tmp_path, monkeypatch):
    family = FAMILY4.replace("death: 1852-11-27", "death: {date: 1852-11-27, media: [sources/census.pdf]}")
    with_sources(tmp_path, family=family)
    opened = []
    monkeypatch.setattr(evidence, "open_externally", lambda target: opened.append(target))

    async def script(pilot, app):
        app.open_person("lovelace-ada")
        await pilot.pause()
        await highlight(pilot, app, "- sources/census.pdf")
        await pilot.press("o")
        await pilot.pause()
        await highlight(pilot, app, "source: census-1851")
        await pilot.press("o")
        await pilot.pause()
        return screen_name(app)

    name = drive(tmp_path, script)
    assert opened == [str(tmp_path / "media" / "sources" / "census.pdf")] and name == "SourceScreen"


def test_o_says_so_when_the_file_is_not_there_yet(tmp_path, monkeypatch):
    with_sources(tmp_path)
    monkeypatch.setattr(evidence, "open_externally", lambda target: pytest.fail("nothing to open"))
    doc = scan(tmp_path)

    async def script(pilot, app):
        notes = []
        app.notify = lambda message, **kw: notes.append(message)
        app.session.stage_plan(plan_attach(workspace(app.session), "lovelace-ada.birth", str(doc)).changes)
        app.open_person("lovelace-ada")
        await pilot.pause()
        await highlight(pilot, app, "lovelace-ada/scan.pdf")
        await pilot.press("o")
        await pilot.pause()
        return notes

    assert "copied into media/ when you write" in drive(tmp_path, script)[-1]


def test_the_diff_lists_a_file_to_copy(tmp_path):
    with_sources(tmp_path)
    doc = scan(tmp_path)

    async def script(pilot, app):
        app.session.stage_plan(plan_attach(workspace(app.session), "lovelace-ada.birth", str(doc)).changes)
        app.review_changes(lambda result: None)
        await pilot.pause()
        return texts(app)

    shown = drive(tmp_path, script)
    assert "media/lovelace-ada/scan.pdf" in shown and "new file" in shown


# ---- the opener ---------------------------------------------------------------------------------------------------
def test_a_file_or_address_is_handed_to_the_system_opener_without_a_shell(monkeypatch):
    calls = []
    monkeypatch.setattr(evidence.sys, "platform", "linux")
    monkeypatch.setattr(evidence.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(evidence.subprocess, "Popen", lambda args, **kw: calls.append((args, kw)))
    assert evidence.open_externally("/tmp/a b.pdf") is None
    (args, kw), = calls
    assert args == ["xdg-open", "/tmp/a b.pdf"] and not kw.get("shell")


def test_no_opener_installed_is_explained(monkeypatch):
    monkeypatch.setattr(evidence.sys, "platform", "linux")
    monkeypatch.setattr(evidence.shutil, "which", lambda name: None)
    assert "no program to open files" in evidence.open_externally("/tmp/a.pdf")


def test_a_path_outside_media_or_missing_is_not_located(tmp_path):
    with_sources(tmp_path)
    assert evidence.location(tmp_path, "sources/census.pdf") == str(tmp_path / "media" / "sources" / "census.pdf")
    assert evidence.location(tmp_path, "../site.yml") is None
    assert evidence.location(tmp_path, "nothing.pdf") is None
    assert evidence.location(tmp_path, "https://example.org/x") == "https://example.org/x"


# ---- review fixes -------------------------------------------------------------------------------------------------
def test_a_sources_file_that_is_not_utf8_opens_the_finder_with_a_problem_not_a_crash(tmp_path):
    with_sources(tmp_path)
    (tmp_path / "sources.yml").write_bytes(b"s1:\n  title: caf\xe9\n")

    async def script(pilot, app):
        return screen_name(app), [i.code for i in app.family.issues]

    name, codes = drive(tmp_path, script)
    assert name == "FinderScreen" and "E-BAD-SOURCES" in codes


def test_o_on_an_absolute_media_path_says_it_is_not_under_media(tmp_path, monkeypatch):
    family = FAMILY.replace("  sex: female\n  birth: {date: 1815-12-10", "  sex: female\n  media: [/etc/hostname]\n  birth: {date: 1815-12-10")
    with_sources(tmp_path, family=family)
    monkeypatch.setattr(evidence, "open_externally", lambda target: pytest.fail("nothing to open"))

    async def script(pilot, app):
        notes = []
        app.notify = lambda message, **kw: notes.append(message)
        app.open_person("lovelace-ada")
        await pilot.pause()
        await highlight(pilot, app, "- /etc/hostname")
        await pilot.press("o")
        await pilot.pause()
        return notes

    assert "not under media" in drive(tmp_path, script)[-1]


def test_deleting_the_line_that_names_a_staged_document_stops_it_being_written(tmp_path):
    with_sources(tmp_path)
    doc = scan(tmp_path)

    async def script(pilot, app):
        app.session.stage_plan(plan_attach(workspace(app.session), "lovelace-ada.birth", str(doc)).changes)
        had = dict(app.session.blobs)
        app.open_person("lovelace-ada")
        await pilot.pause()
        await highlight(pilot, app, "lovelace-ada/scan.pdf")
        await pilot.press("d")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        return had, dict(app.session.live_blobs), app.session.changed_names()

    had, left, names = drive(tmp_path, script)
    assert list(had) == ["media/lovelace-ada/scan.pdf"] and left == {} and "media/lovelace-ada/scan.pdf" not in names


def test_a_citation_is_not_written_when_sources_yml_changed_on_disk_meanwhile(tmp_path):
    from cronicl.core.sourceedit import plan_cite
    from cronicl.tui.session import DiskChanged

    with_sources(tmp_path)
    session = Session(tmp_path)
    session.stage_plan(plan_cite(workspace(session), "census-1851", ["lovelace-ada.birth"]).changes)
    (tmp_path / "sources.yml").write_text("other:\n  title: Other\n")
    with pytest.raises(DiskChanged) as caught:
        session.commit()
    assert caught.value.names == ["sources.yml"]
    assert "census-1851" not in (tmp_path / "family.yml").read_text()


def test_documents_and_sources_are_written_before_the_family_files(tmp_path):
    from cronicl.core.sourceedit import plan_cite_new

    with_sources(tmp_path)
    session = Session(tmp_path)
    session.stage_plan(plan_cite_new(workspace(session), "lovelace-ada.birth", "Reg", files=[str(scan(tmp_path))]).changes)
    assert session.changed_names() == ["media/sources/reg.pdf", "sources.yml", "family.yml"]


def test_an_event_typed_birth_is_not_cited_as_the_birth_field():
    from cronicl.core.sourceedit import fact_spec

    record = {"birth": "1815", "events": [{"type": "Birth", "date": "1815"}]}
    assert fact_spec("ada", record, ("ada", "events", 0, "date")) is None


def test_retyping_the_name_of_a_staged_document_and_back_still_copies_it(tmp_path):
    with_sources(tmp_path)
    doc = scan(tmp_path)

    async def script(pilot, app):
        app.session.stage_plan(plan_attach(workspace(app.session), "lovelace-ada.birth", str(doc)).changes)
        app.open_person("lovelace-ada")
        await pilot.pause()
        for name in ("lovelace-ada/scan2.pdf", "lovelace-ada/scan.pdf"):
            await highlight(pilot, app, "- lovelace-ada/scan")
            await pilot.press("enter")
            await pilot.pause()
            for _ in range(40):
                await pilot.press("backspace")
            await type_text(pilot, name)
            await pilot.press("enter")
            await pilot.pause()
            if name.endswith("scan2.pdf"):
                assert "media/lovelace-ada/scan.pdf" not in app.session.changed_names()
        return app.session.changed_names()

    assert "media/lovelace-ada/scan.pdf" in drive(tmp_path, script)


def test_a_removed_title_can_be_added_back(tmp_path):
    with_sources(tmp_path)

    async def script(pilot, app):
        app.open_source("census-1851")
        await pilot.pause()
        await highlight(pilot, app, "title", "#source-record")
        await pilot.press("d")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        await pilot.press("a")
        await pilot.pause()
        choices = option_texts(app, "#choices")
        await pilot.press("down")  # after "file or link"
        await pilot.press("enter")
        await pilot.pause()
        await type_text(pilot, "Census again")
        await pilot.press("enter")
        await pilot.pause()
        return choices, app.session.extra["sources.yml"]

    choices, text = drive(tmp_path, script)
    assert choices[1].startswith("title") and "title: Census again" in text


def test_o_on_the_title_of_a_file_entry_opens_the_file_not_the_title(tmp_path, monkeypatch):
    with_sources(tmp_path)
    (tmp_path / "sources.yml").write_text(SOURCES.replace("files: [sources/census.pdf]", "files: [{file: sources/census.pdf, title: Census scan}]"))
    opened = []
    monkeypatch.setattr(evidence, "open_externally", lambda target: opened.append(target))

    async def script(pilot, app):
        app.open_source("census-1851")
        await pilot.pause()
        await highlight(pilot, app, "title: Census scan", "#source-record")
        await pilot.press("o")
        await pilot.pause()

    drive(tmp_path, script)
    assert opened == [str(tmp_path / "media" / "sources" / "census.pdf")]


def test_a_title_with_a_backslash_shows_as_written(tmp_path):
    folder(tmp_path, site=SITE4, extra={"sources.yml": "s1:\n  title: 'ends with backslash\\'\n"})

    async def script(pilot, app):
        app.open_source("s1")
        await pilot.pause()
        return str(app.screen.query_one("#source-head").content)

    shown = drive(tmp_path, script)
    assert "ends with backslash\\" in shown and "[/b]" not in shown


def test_unreadable_sources_are_refused_before_anything_is_asked(tmp_path):
    with_sources(tmp_path)
    (tmp_path / "sources.yml").write_bytes(b"s1:\n  title: caf\xe9\n")

    async def script(pilot, app):
        notes = []
        app.notify = lambda message, **kw: notes.append(message)
        await pilot.press("f3")
        await pilot.press("n")
        await pilot.pause()
        return screen_name(app), notes

    name, notes = drive(tmp_path, script)
    assert name == "SourcesScreen" and "cannot be read in full" in notes[-1]


def test_a_couple_without_a_record_is_not_offered_an_attachment(tmp_path):
    family = FAMILY.replace(
        "byron-george + milbanke-annabella:\n  events:\n    - {type: marriage, date: 1815-01-02, place: \"Seaham, England\"}\n\n", ""
    )
    with_sources(tmp_path, family=family)

    async def script(pilot, app):
        app.open_person("byron-george")
        await pilot.pause()
        await highlight(pilot, app, "Annabella")
        await pilot.press("a")
        await pilot.pause()
        return "\n".join(option_texts(app, "#fields"))

    assert "attach a file or link" not in drive(tmp_path, script)
