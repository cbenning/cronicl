"""The CLI's writes (edit, rename, new, import-gedcom) all go through one helper: parse first, then write all or none."""
import os
import stat

import pytest

from cronicl.cli import main
from cronicl.core.edit import EditError
from cronicl.core.safewrite import PartialWrite, write_files
from cronicl.core.store import load_tree

SAMPLE = """0 HEAD
1 GEDC
2 VERS 5.5.1
0 @I1@ INDI
1 NAME Ada /Lovelace/
1 NOTE Notes.
0 TRLR
"""


def run(*argv):
    return main([str(a) for a in argv])


def leftovers(folder):
    return [p.name for p in folder.rglob("*") if p.name.startswith(".") and p.is_file()]


def test_unreadable_text_is_refused_and_nothing_is_written(tmp_path):
    good, bad = tmp_path / "a.yml", tmp_path / "b.yml"
    good.write_text("a: {}\n", encoding="utf-8")
    bad.write_text("b: {}\n", encoding="utf-8")
    with pytest.raises(EditError, match="b.yml"):
        write_files({good: "a:\n  name: {given: A}\n", bad: "b: [\n"})
    assert good.read_text(encoding="utf-8") == "a: {}\n" and bad.read_text(encoding="utf-8") == "b: {}\n"
    assert leftovers(tmp_path) == []


def test_bytes_are_written_as_given_and_text_byte_for_byte(tmp_path):
    write_files({tmp_path / "x.yml": "\ufeffa: {}\r\n", tmp_path / "sub" / "raw.ged": b"0 HEAD\r\n"})
    assert (tmp_path / "x.yml").read_bytes() == "\ufeffa: {}\r\n".encode("utf-8")
    assert (tmp_path / "sub" / "raw.ged").read_bytes() == b"0 HEAD\r\n"


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_the_file_mode_is_kept_and_a_new_file_follows_the_umask(tmp_path):
    path = tmp_path / "family.yml"
    path.write_text("a: {}\n", encoding="utf-8")
    path.chmod(0o640)
    write_files({path: "a:\n  living: true\n", tmp_path / "new.yml": "b: {}\n"})
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    umask = os.umask(0)
    os.umask(umask)
    assert stat.S_IMODE((tmp_path / "new.yml").stat().st_mode) == 0o666 & ~umask


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs file permissions that bind")
def test_a_rename_across_files_writes_none_when_one_is_read_only(tmp_path, write_family):
    write_family(tmp_path, "a:\n  name: {given: A}\n", "family/one.yml")
    two = write_family(tmp_path, "b:\n  name: {given: B}\n  parents: [a]\n", "family/two.yml")
    one_before = (tmp_path / "family/one.yml").read_bytes()
    two.chmod(0o444)
    try:
        assert run("rename", "a", "z", "--dir", tmp_path, "--apply") == 2
    finally:
        two.chmod(0o644)
    assert (tmp_path / "family/one.yml").read_bytes() == one_before
    assert leftovers(tmp_path) == []


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs file permissions that bind")
def test_mark_living_and_new_on_a_read_only_file_exit_cleanly(tmp_path, write_family):
    path = write_family(tmp_path, "a:\n  name: {given: A}\n")
    path.chmod(0o444)
    try:
        assert run("edit", "mark-living", "a", "--dir", tmp_path, "--apply") == 2
        assert run("new", "--given", "B", "--dir", tmp_path, "--apply") == 2
    finally:
        path.chmod(0o644)
    assert path.read_text(encoding="utf-8") == "a:\n  name: {given: A}\n"


def test_new_on_an_empty_braces_family_writes_a_readable_file(tmp_path, write_family):
    path = write_family(tmp_path, "# my family\n{}\n")
    assert run("new", "--given", "Ada", "--dir", tmp_path, "--apply") == 0
    tree, issues = load_tree(tmp_path)
    assert list(tree.people) == ["ada"] and [i for i in issues if i.severity == "error"] == []
    assert path.read_text(encoding="utf-8").startswith("# my family\n")


def test_import_writes_nothing_when_one_of_its_files_cannot_be_written(tmp_path):
    (tmp_path / "family.yml").write_text("# empty\n", encoding="utf-8")
    (tmp_path / "site.yml").write_text("title: T\nschema_version: 3\n", encoding="utf-8")
    (tmp_path / "archive").write_text("not a folder", encoding="utf-8")
    ged = tmp_path / "in.ged"
    ged.write_text(SAMPLE, encoding="utf-8")
    assert run("import-gedcom", ged, "--dir", tmp_path, "--apply") == 2
    assert (tmp_path / "family.yml").read_text(encoding="utf-8") == "# empty\n"


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_the_temporary_copy_of_a_private_file_is_never_readable_by_others(tmp_path, monkeypatch):
    path = tmp_path / "family.yml"
    path.write_text("a: {}\n", encoding="utf-8")
    path.chmod(0o600)
    modes, real = [], os.fsync

    def spy(fd):
        modes.append(stat.S_IMODE(os.fstat(fd).st_mode))
        real(fd)

    monkeypatch.setattr("cronicl.core.safewrite.os.fsync", spy)
    write_files({path: "a:\n  living: true\n"})
    assert modes[0] & 0o077 == 0 and stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize("where", ["fsync", "replace"])
def test_an_interrupt_leaves_no_temporary_file_behind(tmp_path, monkeypatch, where):
    one, two = tmp_path / "one.yml", tmp_path / "two.yml"
    for path in (one, two):
        path.write_text("a: {}\n", encoding="utf-8")
    calls, real = [], getattr(os, where)

    def interrupted(*args):
        calls.append(args)
        if len(calls) == (2 if where == "fsync" else 1):
            raise KeyboardInterrupt
        return real(*args)

    monkeypatch.setattr(f"cronicl.core.safewrite.os.{where}", interrupted)
    with pytest.raises(KeyboardInterrupt):
        write_files({one: "a:\n  living: true\n", two: "a:\n  living: true\n"})
    assert leftovers(tmp_path) == []
    assert one.read_text(encoding="utf-8") == "a: {}\n" and two.read_text(encoding="utf-8") == "a: {}\n"


def test_a_replace_that_fails_after_the_first_names_what_was_written(tmp_path, monkeypatch):
    one, two, three = (tmp_path / f"{n}.yml" for n in ("one", "two", "three"))
    for path in (one, two, three):
        path.write_text("a: {}\n", encoding="utf-8")
    calls, real = [], os.replace

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) == 2:
            raise PermissionError("read-only")
        return real(src, dst)

    monkeypatch.setattr("cronicl.core.safewrite.os.replace", flaky)
    with pytest.raises(PartialWrite) as err:
        write_files({path: "a:\n  living: true\n" for path in (one, two, three)})
    assert err.value.written == [one] and err.value.failed == [two, three]
    assert "one.yml" in str(err.value) and "two.yml" in str(err.value)
    assert leftovers(tmp_path) == []
    assert "living" in one.read_text(encoding="utf-8") and "living" not in two.read_text(encoding="utf-8")


def test_a_result_with_no_records_is_refused_when_the_file_had_some(tmp_path):
    path = tmp_path / "family.yml"
    path.write_text("a: {}\n", encoding="utf-8")
    for emptied in ("", "# nothing left\n", "{}\n"):
        with pytest.raises(EditError, match="every record"):
            write_files({path: emptied})
    assert path.read_text(encoding="utf-8") == "a: {}\n"
    write_files({tmp_path / "fresh.yml": "# a new, empty family\n"})  # nothing to lose in a file that had no records


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs file permissions that bind")
def test_a_file_whose_text_is_unchanged_is_left_alone(tmp_path):
    same, other = tmp_path / "same.yml", tmp_path / "other.yml"
    same.write_text("a: {}\n", encoding="utf-8")
    other.write_text("b: {}\n", encoding="utf-8")
    same.chmod(0o444)
    inode = same.stat().st_ino
    write_files({same: "a: {}\n", other: "b:\n  living: true\n"})
    assert same.stat().st_ino == inode and "living" in other.read_text(encoding="utf-8")
