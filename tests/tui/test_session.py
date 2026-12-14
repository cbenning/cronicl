import os
from pathlib import Path

import pytest

from conftest import FAMILY, SITE, folder
from cronicl.core.recordedit import set_value
from cronicl.core.edit import EditError
from cronicl.core.safewrite import PartialWrite
from cronicl.tui.session import DiskChanged, ReloadFailed, Session, Unreadable


def session_for(tmp_path, family=FAMILY, **kw):
    folder(tmp_path, family=family, **kw)
    return Session(tmp_path)


def test_staging_a_change_shows_in_the_diff_and_not_on_disk(tmp_path):
    session = session_for(tmp_path)
    session.stage("family.yml", set_value(session.staged["family.yml"], ("lovelace-ada", "sex"), "other"))
    assert session.changed
    diff = session.diff()
    assert len(diff) == 1 and diff[0].name == "family.yml"
    assert "-  sex: female" in diff[0].text and "+  sex: other" in diff[0].text
    assert (tmp_path / "family.yml").read_text(encoding="utf-8") == FAMILY


def test_commit_writes_only_the_change_and_reloads(tmp_path):
    session = session_for(tmp_path)
    old = (tmp_path / "family.yml").read_bytes()
    session.stage("family.yml", set_value(session.staged["family.yml"], ("lovelace-ada", "sex"), "other"))
    session.commit()
    new = (tmp_path / "family.yml").read_bytes()
    assert new == old.replace(b"  sex: female\n  birth: {date: 1815-12-10", b"  sex: other\n  birth: {date: 1815-12-10")
    assert not session.changed and session.family.tree.people["lovelace-ada"].sex == "U"


def test_commit_refuses_when_the_file_changed_on_disk_and_writes_nothing(tmp_path):
    session = session_for(tmp_path)
    session.stage("family.yml", set_value(session.staged["family.yml"], ("lovelace-ada", "sex"), "other"))
    (tmp_path / "family.yml").write_text(FAMILY + "\n# edited elsewhere\n", encoding="utf-8")
    before = (tmp_path / "family.yml").read_bytes()
    with pytest.raises(DiskChanged) as err:
        session.commit()
    assert err.value.names == ["family.yml"]
    assert (tmp_path / "family.yml").read_bytes() == before and session.changed


def test_a_same_size_edit_with_the_same_mtime_is_still_noticed(tmp_path):
    session = session_for(tmp_path)
    path = tmp_path / "family.yml"
    stamp = path.stat()
    session.stage("family.yml", set_value(session.staged["family.yml"], ("lovelace-ada", "sex"), "other"))
    swapped = FAMILY.replace("George", "Georgf")
    path.write_text(swapped, encoding="utf-8")
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    with pytest.raises(DiskChanged):
        session.commit()


def test_commit_is_atomic_when_the_replace_fails(tmp_path, monkeypatch):
    session = session_for(tmp_path)
    session.stage("family.yml", set_value(session.staged["family.yml"], ("lovelace-ada", "sex"), "other"))

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("cronicl.core.safewrite.os.replace", boom)
    with pytest.raises(EditError, match="nothing was written"):
        session.commit()
    assert (tmp_path / "family.yml").read_text(encoding="utf-8") == FAMILY
    assert sorted(p.name for p in tmp_path.iterdir()) == ["family.yml", "site.yml"]  # no temp file left behind
    assert session.changed


def test_crlf_and_a_byte_order_mark_survive_a_write(tmp_path):
    raw = ("﻿" + FAMILY).replace("\n", "\r\n")
    (tmp_path / "site.yml").write_text(SITE, encoding="utf-8")
    (tmp_path / "family.yml").write_bytes(raw.encode("utf-8"))
    session = Session(tmp_path)
    session.stage("family.yml", set_value(session.staged["family.yml"], ("lovelace-ada", "death"), "1853"))
    session.commit()
    data = (tmp_path / "family.yml").read_bytes()
    assert data.startswith(b"\xef\xbb\xbf") and b"\n" not in data.replace(b"\r\n", b"") and b"death: 1853" in data


def test_discard_drops_staged_changes_and_leaves_the_disk_alone(tmp_path):
    session = session_for(tmp_path)
    session.stage("family.yml", set_value(session.staged["family.yml"], ("lovelace-ada", "sex"), "other"))
    session.discard()
    assert not session.changed and session.staged["family.yml"] == FAMILY
    assert (tmp_path / "family.yml").read_text(encoding="utf-8") == FAMILY


def test_the_family_and_its_issues_follow_the_staged_text(tmp_path):
    session = session_for(tmp_path)
    assert not [i for i in session.family.issues if i.code == "W-BAD-SEX"]
    session.stage("family.yml", set_value(session.staged["family.yml"], ("lovelace-ada", "sex"), "M"))
    assert [i.code for i in session.family.issues if i.code == "W-BAD-SEX"] == ["W-BAD-SEX"]


def test_unreadable_text_is_refused_when_staged_so_it_can_never_be_written(tmp_path):
    session = session_for(tmp_path)
    with pytest.raises(Unreadable):
        session.stage("family.yml", "a: [unclosed\n")
    assert not session.changed
    assert (tmp_path / "family.yml").read_text(encoding="utf-8") == FAMILY


def test_a_folder_of_files_diffs_and_writes_each_changed_file_only(tmp_path):
    (tmp_path / "site.yml").write_text(SITE, encoding="utf-8")
    (tmp_path / "family").mkdir()
    (tmp_path / "family" / "one.yml").write_text("a: {name: {given: A}}\n", encoding="utf-8")
    (tmp_path / "family" / "two.yml").write_text("b: {name: {given: B}}\n", encoding="utf-8")
    session = Session(tmp_path)
    session.stage("family/two.yml", set_value(session.staged["family/two.yml"], ("b", "sex"), "male"))
    assert [d.name for d in session.diff()] == ["family/two.yml"]
    before = (tmp_path / "family" / "one.yml").stat().st_mtime_ns
    session.commit()
    assert "sex: male" in (tmp_path / "family" / "two.yml").read_text(encoding="utf-8")
    assert (tmp_path / "family" / "one.yml").stat().st_mtime_ns == before


def test_file_mode_is_kept(tmp_path):
    session = session_for(tmp_path)
    os.chmod(tmp_path / "family.yml", 0o640)
    session = Session(tmp_path)
    session.stage("family.yml", set_value(session.staged["family.yml"], ("lovelace-ada", "sex"), "other"))
    session.commit()
    assert (os.stat(tmp_path / "family.yml").st_mode & 0o777) == 0o640


def test_staging_text_that_does_not_parse_is_refused_and_leaves_the_stage_alone(tmp_path):
    session = session_for(tmp_path)
    with pytest.raises(Unreadable):
        session.stage("family.yml", "a: [unclosed\n")
    assert session.staged["family.yml"] == FAMILY and not session.changed


def test_a_symlinked_family_file_is_written_through_and_the_link_stays(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "family.yml").write_text(FAMILY, encoding="utf-8")
    (tmp_path / "data").mkdir()
    os.symlink(tmp_path / "real" / "family.yml", tmp_path / "data" / "family.yml")
    (tmp_path / "data" / "site.yml").write_text(SITE, encoding="utf-8")
    session = Session(tmp_path / "data")
    session.stage("family.yml", set_value(session.staged["family.yml"], ("lovelace-ada", "sex"), "other"))
    session.commit()
    assert (tmp_path / "data" / "family.yml").is_symlink()
    assert "sex: other" in (tmp_path / "real" / "family.yml").read_text(encoding="utf-8")


def test_a_partial_multi_file_write_does_not_make_the_written_file_look_stale(tmp_path, monkeypatch):
    (tmp_path / "site.yml").write_text(SITE, encoding="utf-8")
    (tmp_path / "family").mkdir()
    (tmp_path / "family" / "one.yml").write_text("a: {name: {given: A}}\n", encoding="utf-8")
    (tmp_path / "family" / "two.yml").write_text("b: {name: {given: B}}\n", encoding="utf-8")
    session = Session(tmp_path)
    session.stage("family/one.yml", set_value(session.staged["family/one.yml"], ("a", "sex"), "male"))
    session.stage("family/two.yml", set_value(session.staged["family/two.yml"], ("b", "sex"), "male"))
    real = os.replace
    calls = []

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) == 2:
            raise PermissionError("read-only")
        return real(src, dst)

    monkeypatch.setattr("cronicl.core.safewrite.os.replace", flaky)
    with pytest.raises(PartialWrite):
        session.commit()
    monkeypatch.setattr("cronicl.core.safewrite.os.replace", real)
    session.commit()  # the retry writes only the second file and does not call the first one changed on disk
    assert "sex: male" in (tmp_path / "family" / "two.yml").read_text(encoding="utf-8")


def two_files(tmp_path):
    (tmp_path / "site.yml").write_text(SITE, encoding="utf-8")
    (tmp_path / "family").mkdir()
    (tmp_path / "family" / "one.yml").write_text("a: {name: {given: A}}\n", encoding="utf-8")
    (tmp_path / "family" / "two.yml").write_text("b: {name: {given: B}}\n", encoding="utf-8")
    session = Session(tmp_path)
    session.stage("family/one.yml", set_value(session.staged["family/one.yml"], ("a", "sex"), "male"))
    session.stage("family/two.yml", set_value(session.staged["family/two.yml"], ("b", "sex"), "male"))
    return session


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root can write a read-only file")
def test_a_read_only_file_stops_the_whole_commit_before_anything_is_written(tmp_path):
    session = two_files(tmp_path)
    os.chmod(tmp_path / "family" / "two.yml", 0o444)
    with pytest.raises(EditError, match="read-only"):
        session.commit()
    assert (tmp_path / "family" / "one.yml").read_text(encoding="utf-8") == "a: {name: {given: A}}\n"
    assert sorted(p.name for p in (tmp_path / "family").iterdir()) == ["one.yml", "two.yml"]
    assert session.changed_names() == ["family/one.yml", "family/two.yml"]


def test_every_temp_file_is_written_before_any_file_is_replaced(tmp_path, monkeypatch):
    session = two_files(tmp_path)
    real = os.replace
    seen = []

    def watch(src, dst):
        seen.append(sorted(p.name for p in Path(dst).parent.iterdir() if p.name.startswith(".")))
        return real(src, dst)

    monkeypatch.setattr("cronicl.core.safewrite.os.replace", watch)
    session.commit()
    assert len(seen[0]) == 2  # both temp files exist when the first replace runs


def test_a_replace_that_fails_midway_says_which_files_were_written(tmp_path, monkeypatch):
    session = two_files(tmp_path)
    real = os.replace
    calls = []

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) == 2:
            raise PermissionError("read-only")
        return real(src, dst)

    monkeypatch.setattr("cronicl.core.safewrite.os.replace", flaky)
    with pytest.raises(PartialWrite) as err:
        session.commit()
    assert err.value.written == [tmp_path / "family" / "one.yml"] and err.value.failed == [tmp_path / "family" / "two.yml"]
    assert "one.yml" in str(err.value) and "two.yml" in str(err.value)
    assert session.changed_names() == ["family/two.yml"]  # the written file is no longer pending
    assert "sex: male" in (tmp_path / "family" / "one.yml").read_text(encoding="utf-8")
    assert sorted(p.name for p in (tmp_path / "family").iterdir()) == ["one.yml", "two.yml"]  # no temp file left behind


def test_a_touched_file_does_not_block_saving(tmp_path):
    session = session_for(tmp_path)
    session.stage("family.yml", set_value(session.staged["family.yml"], ("lovelace-ada", "sex"), "other"))
    path = tmp_path / "family.yml"
    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 5_000_000_000))
    session.commit()
    assert "sex: other" in path.read_text(encoding="utf-8")


def test_a_save_elsewhere_right_after_loading_is_not_overwritten(tmp_path, monkeypatch):
    folder(tmp_path)
    path = tmp_path / "family.yml"
    real = Path.read_bytes
    done = []

    def read_then_someone_saves(self):
        data = real(self)
        if self.name == "family.yml" and not done:
            done.append(True)
            path.write_text(FAMILY + "# saved elsewhere\n", encoding="utf-8")
        return data

    monkeypatch.setattr(Path, "read_bytes", read_then_someone_saves)
    session = Session(tmp_path)
    monkeypatch.setattr(Path, "read_bytes", real)
    session.stage("family.yml", set_value(session.staged["family.yml"], ("lovelace-ada", "sex"), "other"))
    with pytest.raises(DiskChanged):
        session.commit()
    assert path.read_text(encoding="utf-8").endswith("# saved elsewhere\n")


def test_a_failing_reload_after_a_write_is_not_reported_as_a_write_failure(tmp_path, monkeypatch):
    session = session_for(tmp_path)
    session.stage("family.yml", set_value(session.staged["family.yml"], ("lovelace-ada", "sex"), "other"))

    def broken(data_dir, stamps=None):
        raise OSError("cannot read")

    monkeypatch.setattr("cronicl.tui.session.read_disk", broken)
    with pytest.raises(ReloadFailed) as err:
        session.commit()
    assert not isinstance(err.value, OSError) and "could not write" not in str(err.value).lower()
    assert "sex: other" in (tmp_path / "family.yml").read_text(encoding="utf-8")
    assert not session.changed


def test_a_new_file_gets_the_usual_mode_not_0600(tmp_path):
    session = two_files(tmp_path)
    session.stage("family/three.yml", "c: {name: {given: C}}\n")
    old = os.umask(0o022)
    try:
        session.commit()
    finally:
        os.umask(old)
    assert (os.stat(tmp_path / "family" / "three.yml").st_mode & 0o777) == 0o644


def test_an_interrupt_between_replaces_removes_every_temp_file_and_keeps_the_written_one_settled(tmp_path, monkeypatch):
    session = two_files(tmp_path)
    real, calls = os.replace, []

    def interrupted(src, dst):
        calls.append(dst)
        if len(calls) == 2:
            raise KeyboardInterrupt
        real(src, dst)

    monkeypatch.setattr("cronicl.core.safewrite.os.replace", interrupted)
    with pytest.raises(KeyboardInterrupt):
        session.commit()
    assert sorted(p.name for p in (tmp_path / "family").iterdir()) == ["one.yml", "two.yml"]
    assert "sex: male" in (tmp_path / "family" / "one.yml").read_text(encoding="utf-8")
    assert session.changed_names() == ["family/two.yml"]


def test_a_file_deleted_while_the_session_is_open_blocks_the_commit(tmp_path):
    session = two_files(tmp_path)
    (tmp_path / "family" / "two.yml").unlink()
    with pytest.raises(DiskChanged) as err:
        session.commit()
    assert err.value.names == ["family/two.yml"]
    assert "sex" not in (tmp_path / "family" / "one.yml").read_text(encoding="utf-8")
