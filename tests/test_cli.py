import json
import re
from pathlib import Path

import pytest

from cronicl.cli import main


def run(*argv):
    return main([str(a) for a in argv])


def tree_files(root: Path):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_init_creates_a_data_repo_and_refuses_to_overwrite(tmp_path):
    assert run("init", "--dir", tmp_path) == 0
    site = (tmp_path / "site.yml").read_text(encoding="utf-8")
    assert "schema_version: 4" in site
    assert re.search(r"id_salt: [0-9a-f]{16}", site)
    assert "living: full" in site  # redaction is opt-in
    assert (tmp_path / "family.yml").is_file() and (tmp_path / "archive").is_dir() and not (tmp_path / "people").exists()
    assert run("init", "--dir", tmp_path) == 2


def test_check_exit_codes_and_json(tmp_path, write_family, capsys):
    write_family(tmp_path, "smith-bob:\n  name: {given: Bob, surname: Smith}\n  parents: [ghost]\n")
    capsys.readouterr()
    assert run("check", "--dir", tmp_path, "--format", "json") == 1
    out = json.loads(capsys.readouterr().out)
    assert {i["code"] for i in out} >= {"E-DANGLING-REF"}
    assert all({"code", "severity", "message", "path", "line"} <= set(i) for i in out)
    assert [i["line"] for i in out if i["code"] == "E-DANGLING-REF"] == [3]


def test_check_warnings_only_pass_unless_strict(tmp_path, write_family):
    write_family(tmp_path, "smith-bob:\n  name: {given: Bob, surname: Smith}\n  birht: 1950\n")
    assert run("check", "--dir", tmp_path) == 0
    assert run("check", "--dir", tmp_path, "--strict") == 1


def test_import_dry_run_writes_nothing(tmp_path, sample_ged, capsys):
    run("init", "--dir", tmp_path)
    before = tree_files(tmp_path)
    capsys.readouterr()
    assert run("import-gedcom", sample_ged, "--dir", tmp_path) == 0
    assert tree_files(tmp_path) == before
    out = capsys.readouterr().out
    assert "8 people" in out and "2 families" in out


def test_import_rejects_ansel_with_exit_2(tmp_path):
    run("init", "--dir", tmp_path)
    bad = tmp_path / "bad.ged"
    bad.write_bytes(b"0 HEAD\n1 CHAR ANSEL\n")
    assert run("import-gedcom", bad, "--dir", tmp_path, "--apply") == 2


def test_end_to_end_import_check_build(tmp_path, sample_ged):
    data = tmp_path / "data"
    out = tmp_path / "out"
    run("init", "--dir", data)
    site = data / "site.yml"
    site.write_text(site.read_text(encoding="utf-8").replace("living: full", "living: placeholder"), encoding="utf-8")
    assert run("import-gedcom", sample_ged, "--dir", data, "--apply") == 0
    assert any((data / "archive").glob("sample-*.ged"))
    assert run("check", "--dir", data) == 0
    assert run("build", "--dir", data, "--out", out) == 0
    for rel in ("index.html", "tree/index.html", "timeline/index.html", "layout.json", "index.json", "viewer.js", "style.css", "p/smith-bob/index.html"):
        assert (out / rel).exists(), rel
    # Privacy: Jane (born ~1952, no death) and Tom (born 2012) are living and must not appear.
    for rel, data_bytes in tree_files(out).items():
        text = data_bytes.decode("utf-8", errors="ignore")
        assert not re.search(r"\bJane\b|\bJones\b|\bTom\b", text), rel
        assert "jones-jane" not in text and "smith-tom" not in text, rel


def test_build_is_deterministic_end_to_end(tmp_path, sample_ged):
    data = tmp_path / "data"
    run("init", "--dir", data)
    run("import-gedcom", sample_ged, "--dir", data, "--apply")
    run("build", "--dir", data, "--out", tmp_path / "a")
    run("build", "--dir", data, "--out", tmp_path / "b")
    assert tree_files(tmp_path / "a") == tree_files(tmp_path / "b")


def test_a_person_added_with_new_appears_in_the_build(tmp_path, sample_ged):
    data = tmp_path / "data"
    run("init", "--dir", data)
    run("import-gedcom", sample_ged, "--dir", data, "--apply")
    assert run("new", "--dir", data, "--given", "Henry", "--surname", "Smith", "--birth", "1890", "--death", "1960", "--apply") == 0
    assert run("check", "--dir", data) == 0
    assert run("build", "--dir", data, "--out", tmp_path / "out") == 0
    index = json.loads((tmp_path / "out" / "index.json").read_text(encoding="utf-8"))
    assert "smith-henry" in [e["id"] for e in index]


def test_new_refuses_a_family_file_that_is_not_utf8(tmp_path, write_family, capsys):
    write_family(tmp_path, "a:\n  name: {given: A}\n")
    path = tmp_path / "family.yml"
    path.write_bytes(path.read_bytes() + "b:\n  name: {given: Caf\u00e9}\n".encode("latin-1"))
    before = path.read_bytes()
    assert run("new", "--dir", tmp_path, "--given", "X", "--surname", "Y", "--apply") == 2
    assert "family.yml is not valid UTF-8" in capsys.readouterr().err
    assert path.read_bytes() == before


def test_build_refuses_when_check_has_errors(tmp_path, write_family):
    # Review focus 5: a cycle must block the build, not hang it.
    write_family(tmp_path, "a:\n  name: {given: A}\n  parents: [a]\n")
    assert run("build", "--dir", tmp_path, "--out", tmp_path / "out") == 1
    assert not (tmp_path / "out" / "index.html").exists()


def test_schema_prints_valid_json(capsys):
    assert run("schema") == 0
    schema = json.loads(capsys.readouterr().out)
    assert schema["title"] == "cronicl family.yml"
    person = schema["$defs"]["person"]["oneOf"][-1]["properties"]
    assert {"name", "birth", "death", "parents", "events", "refs", "bio"} <= set(person)
    assert "spouse" not in person and "children" not in person and "partnerships" not in person


def test_build_does_not_redact_unless_asked(tmp_path, sample_ged):
    data = tmp_path / "data"
    run("init", "--dir", data)  # init writes privacy.living: full
    run("import-gedcom", sample_ged, "--dir", data, "--apply")
    run("build", "--dir", data, "--out", tmp_path / "out")
    index = (tmp_path / "out" / "index.json").read_text(encoding="utf-8")
    assert "Jane Jones" in index and "Tom Smith" in index and "Living" not in index


def test_build_with_no_privacy_key_does_not_redact(tmp_path, sample_ged, write):
    data = tmp_path / "data"
    write(data, "site.yml", "title: T\nschema_version: 3\n")
    run("import-gedcom", sample_ged, "--dir", data, "--apply")
    run("build", "--dir", data, "--out", tmp_path / "out")
    assert "Jane Jones" in (tmp_path / "out" / "index.json").read_text(encoding="utf-8")


def test_serve_sends_no_cache_headers_so_a_rebuilt_viewer_is_never_stale(tmp_path):
    import threading
    import urllib.request

    from cronicl.cli import NoCacheHandler, make_server

    (tmp_path / "viewer.js").write_text("console.log(1)", encoding="utf-8")
    server = make_server(tmp_path, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/viewer.js") as response:
            assert "no-cache" in response.headers["Cache-Control"]
    finally:
        server.shutdown()
        server.server_close()
    assert issubclass(NoCacheHandler, __import__("http.server").server.SimpleHTTPRequestHandler)
    assert server.allow_reuse_address  # restarting serve must not hit "Address already in use"


def test_build_warns_when_living_people_are_published(tmp_path, write_family, capsys):
    root = tmp_path / "fam"
    write_family(root, "kid:\n  name: {given: Kid}\n  birth: 1990\nold:\n  name: {given: Old}\n  birth: 1800\n")
    (root / "site.yml").write_text("title: T\nschema_version: 3\nprivacy:\n  living: full\n", encoding="utf-8")
    assert main(["build", "--dir", str(root)]) == 0
    out = capsys.readouterr().out
    assert "W-PRIVACY-OFF" in out and "1 person is treated as living" in out


def test_build_is_quiet_when_redaction_is_on(tmp_path, write_family, capsys):
    root = tmp_path / "fam"
    write_family(root, "kid:\n  name: {given: Kid}\n  birth: 1990\n")
    (root / "site.yml").write_text("title: T\nschema_version: 3\nprivacy:\n  living: placeholder\n  id_salt: s\n", encoding="utf-8")
    assert main(["build", "--dir", str(root)]) == 0
    assert "W-PRIVACY-OFF" not in capsys.readouterr().out


def test_init_creates_media_folder(tmp_path):
    assert main(["init", "--dir", str(tmp_path / "fam")]) == 0
    assert (tmp_path / "fam" / "media" / ".gitkeep").exists()


def test_build_refuses_to_write_over_the_data_folder(tmp_path, write_family):
    root = tmp_path / "fam"
    write_family(root, "a:\n  name: {given: A}\n")
    (root / "media").mkdir(exist_ok=True)
    (root / "media" / "keep.jpg").write_bytes(b"x")
    assert main(["build", "--dir", str(root), "--out", str(root)]) == 2
    assert (root / "family.yml").exists() and (root / "media" / "keep.jpg").exists()
    assert main(["build", "--dir", str(root), "--out", str(root / "media")]) == 2
    assert (root / "media" / "keep.jpg").exists()
    assert main(["build", "--dir", str(root), "--out", str(root / "family")]) == 2


def _site_with_a_living_person(tmp_path, write_family, site_yml):
    data = tmp_path / "data"
    write_family(data, "kid:\n  name: {given: Secretname, surname: Livingperson}\n  birth: 2020\n")
    (data / "site.yml").write_text(site_yml, encoding="utf-8")
    return data


def _everything(out: Path) -> str:
    return "".join(p.read_text(encoding="utf-8", errors="ignore") for p in out.rglob("*") if p.is_file() and p.suffix in (".html", ".json"))



@pytest.mark.parametrize(
    "site_yml",
    [
        "schema_version: 3\nprivacy:\n  living: nope\n",
        "schema_version: 3\nprivacy: hidden\n",
        "schema_version: 3\nprivacy:\n  living:\n",
        "schema_version: 3\nprivacy:\n\tliving: hidden\n",  # tab: unreadable
        "- a\n- b\n",
    ],
)
def test_a_broken_privacy_setting_fails_closed_even_when_errors_are_ignored(tmp_path, write_family, site_yml):
    data = _site_with_a_living_person(tmp_path, write_family, site_yml)
    assert run("build", "--dir", data, "--out", tmp_path / "out", "--ignore-errors") == 0
    assert "Secretname" not in _everything(tmp_path / "out")
    assert not (tmp_path / "out" / "p" / "kid").exists()  # nor the real id


def test_a_bad_cutoff_does_not_crash_the_build(tmp_path, write_family):
    data = _site_with_a_living_person(tmp_path, write_family, "schema_version: 3\nprivacy:\n  living: placeholder\n  cutoff_years: abc\n  id_salt: s\n")
    assert run("build", "--dir", data, "--out", tmp_path / "out") == 0
    assert "Secretname" not in _everything(tmp_path / "out")


def test_placeholder_without_a_salt_refuses_to_build_unless_errors_are_ignored(tmp_path, write_family, capsys):
    data = _site_with_a_living_person(tmp_path, write_family, "schema_version: 3\nprivacy:\n  living: placeholder\n")
    capsys.readouterr()
    assert run("check", "--dir", data) == 1
    assert "E-PRIVACY-NO-SALT" in capsys.readouterr().out
    assert run("build", "--dir", data, "--out", tmp_path / "out") == 1
    assert "E-PRIVACY-NO-SALT" in capsys.readouterr().out and not (tmp_path / "out").exists()
    assert run("build", "--dir", data, "--out", tmp_path / "out", "--ignore-errors") == 0
    assert "Secretname" not in _everything(tmp_path / "out")


def test_mode_words_and_text_numbers_in_site_yml_work(tmp_path, write_family):
    data = _site_with_a_living_person(tmp_path, write_family, "schema_version: 3\nprivacy:\n  living: Placeholder\n  cutoff_years: '25'\n  id_salt: s\n")
    assert run("build", "--dir", data, "--out", tmp_path / "out") == 0
    assert "Secretname" not in _everything(tmp_path / "out")


def test_warning_summary_formats():
    from cronicl.cli import warning_summary
    from cronicl.core.issues import Issue

    assert warning_summary([]) == ""
    assert warning_summary([Issue("W-A", "x")]) == "1 warning: 1 W-A (run cronicl check for details)"
    many = [Issue("W-UNKNOWN-KEY", "x")] * 3 + [Issue("W-BAD-LIVING", "x")] + [Issue(f"W-C{n}", "x") for n in range(5)]
    text = warning_summary(many)
    assert text.startswith("9 warnings: 3 W-UNKNOWN-KEY, 1 W-BAD-LIVING, 1 W-C0, 1 W-C1, 1 W-C2, ... (run cronicl check for details)")


def test_build_prints_one_summary_line_for_warnings(tmp_path, write_family, capsys):
    data = tmp_path / "data"
    write_family(data, "a:\n  name: {given: Ann, surname: Lee}\n  birht: 1950\n  livng: no\n  living: maybe\n")
    capsys.readouterr()
    assert run("build", "--dir", data, "--out", tmp_path / "out") == 0
    out = capsys.readouterr().out
    assert "3 warnings: 2 W-UNKNOWN-KEY, 1 W-LIVING-FALSE (run cronicl check for details)" in out
    assert "did you mean" not in out and "unknown key" not in out


def test_build_prints_errors_in_full_and_stops(tmp_path, write_family, capsys):
    data = tmp_path / "data"
    write_family(data, "a:\n  name: {given: Ann}\n  parents: [ghost]\n")
    capsys.readouterr()
    assert run("build", "--dir", data, "--out", tmp_path / "out") == 1
    assert "E-DANGLING-REF" in capsys.readouterr().out


def test_validate_is_an_alias_for_check(tmp_path, write_family, capsys):
    data = tmp_path / "data"
    write_family(data, "a:\n  name: {given: Ann, surname: Lee}\n  birht: 1950\n")
    capsys.readouterr()
    code_check = run("check", "--dir", data, "--format", "json")
    first = capsys.readouterr().out
    code_validate = run("validate", "--dir", data, "--format", "json")
    assert capsys.readouterr().out == first and code_check == code_validate == 0
    assert run("validate", "--dir", data, "--strict") == 1


def test_a_merge_key_in_site_yml_fails_closed(tmp_path, write_family, capsys):
    data = _site_with_a_living_person(
        tmp_path, write_family, "schema_version: 3\nbase: &b\n  living: hidden\n  id_salt: s\nprivacy:\n  <<: *b\n"
    )
    assert run("check", "--dir", data) == 1
    assert "E-BAD-SITE-YML" in capsys.readouterr().out
    assert run("build", "--dir", data, "--out", tmp_path / "out", "--ignore-errors") == 0
    assert "Secretname" not in _everything(tmp_path / "out") and not (tmp_path / "out" / "p" / "kid").exists()


@pytest.mark.parametrize("site_yml", ["schema_version: 3\nplace_groups:\n  [a]: x\n", "schema_version: 3\n? [a, b]\n: y\n"])
def test_a_list_used_as_a_key_is_an_error_not_a_crash(tmp_path, write_family, capsys, site_yml):
    data = _site_with_a_living_person(tmp_path, write_family, site_yml)
    assert run("check", "--dir", data) == 1
    assert "E-BAD-SITE-YML" in capsys.readouterr().out
    assert run("build", "--dir", data, "--out", tmp_path / "out", "--ignore-errors") == 0
    assert "Secretname" not in _everything(tmp_path / "out")


def test_a_list_used_as_a_key_in_a_person_file_is_an_error(tmp_path, write_family, capsys):
    write_family(tmp_path, "a:\n  name: {given: A}\n[note]: hello\n")
    capsys.readouterr()
    assert run("check", "--dir", tmp_path) == 1
    assert "E-BAD-FAMILY" in capsys.readouterr().out


def test_ignoring_errors_says_what_was_ignored(tmp_path, write_family, capsys):
    data = _site_with_a_living_person(tmp_path, write_family, "schema_version: 3\nprivacy: hidden\n")
    capsys.readouterr()
    assert run("build", "--dir", data, "--out", tmp_path / "out", "--ignore-errors") == 0
    out = capsys.readouterr().out
    assert "ignoring 1 error: 1 E-PRIVACY-MODE (run cronicl check for details)" in out
    assert "living people are treated as placeholders" in out


def test_a_text_cutoff_really_applies(tmp_path, write_family):
    from datetime import date

    born = date.today().year - 30
    for cutoff, shown in (("25", True), ("100", False)):
        data = tmp_path / f"data{cutoff}"
        write_family(data, f"mid:\n  name: {{given: Midlife, surname: Person}}\n  birth: {born}\n")
        (data / "site.yml").write_text(f"schema_version: 3\nprivacy:\n  living: placeholder\n  cutoff_years: '{cutoff}'\n  id_salt: s\n", encoding="utf-8")
        assert run("build", "--dir", data, "--out", tmp_path / f"out{cutoff}") == 0
        assert ("Midlife" in _everything(tmp_path / f"out{cutoff}")) is shown, cutoff




# ---- bare `cronicl` opens the TUI, but only on a terminal
def test_bare_cronicl_without_a_terminal_is_still_the_usage_error(capsys, monkeypatch):
    monkeypatch.setattr("cronicl.cli._has_terminal", lambda: False)
    with pytest.raises(SystemExit) as stop:
        main([])
    assert stop.value.code == 2 and "arguments are required" in capsys.readouterr().err


def test_bare_cronicl_on_a_terminal_opens_the_tui_on_the_folder(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr("cronicl.cli._has_terminal", lambda: True)
    monkeypatch.setattr("cronicl.tui.run", lambda folder: opened.append(str(folder)) or 0)
    monkeypatch.delenv("CRONICL_DIR", raising=False)
    assert main([]) == 0 and opened == ["."]
    assert main(["-C", str(tmp_path)]) == 0 and opened[-1] == str(tmp_path)
    assert main([f"--dir={tmp_path}"]) == 0 and opened[-1] == str(tmp_path)
    monkeypatch.setenv("CRONICL_DIR", str(tmp_path))
    assert main([]) == 0 and opened[-1] == str(tmp_path)


def test_a_command_never_opens_the_tui_even_on_a_terminal(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("cronicl.cli._has_terminal", lambda: True)
    monkeypatch.setattr("cronicl.tui.run", lambda folder: pytest.fail("the TUI must not open"))
    assert main(["init", "--dir", str(tmp_path)]) == 0
    assert main(["check", "--dir", str(tmp_path)]) in (0, 1)


# User errors end in `error:` and exit 2, not a traceback (#38) --------------------------------------------------


def _error(capsys):
    err = capsys.readouterr().err
    assert err.startswith("error: ") and "Traceback" not in err
    return err


def test_import_reports_a_missing_or_folder_source(tmp_path, capsys):
    run("init", "--dir", tmp_path)
    capsys.readouterr()
    assert run("import-gedcom", tmp_path / "nope.ged", "--dir", tmp_path) == 2
    assert "nope.ged" in _error(capsys)
    assert run("import-gedcom", tmp_path, "--dir", tmp_path) == 2
    _error(capsys)


def test_import_apply_into_a_missing_folder_is_an_error(tmp_path, sample_ged, capsys):
    assert run("import-gedcom", sample_ged, "--dir", tmp_path / "missing", "--apply") == 2
    _error(capsys)
    assert not (tmp_path / "missing").exists()


def test_import_refuses_a_file_with_no_people(tmp_path, capsys):
    run("init", "--dir", tmp_path)
    before = tree_files(tmp_path)
    junk = tmp_path / "junk.ged"
    junk.write_text("this is not a GEDCOM file\n", encoding="utf-8")
    capsys.readouterr()
    assert run("import-gedcom", junk, "--dir", tmp_path, "--apply") == 2
    assert "no people" in _error(capsys)
    assert tree_files(tmp_path) == {**before, "junk.ged": junk.read_bytes()}


def test_import_dry_run_says_when_apply_would_refuse(tmp_path, sample_ged, capsys):
    run("init", "--dir", tmp_path)
    run("import-gedcom", sample_ged, "--dir", tmp_path, "--apply")
    capsys.readouterr()
    assert run("import-gedcom", sample_ged, "--dir", tmp_path) == 2
    captured = capsys.readouterr()
    assert "re-run with --apply" not in captured.out
    assert captured.err.startswith("error: ") and "already has people" in captured.err


def test_serve_reports_a_port_in_use_or_out_of_range(tmp_path, write_family, capsys):
    import socket

    write_family(tmp_path, "a:\n  name: {given: A}\n")
    out = tmp_path / "out"
    assert run("serve", "--dir", tmp_path, "--out", out, "--port", "70000") == 2
    assert "70000" in _error(capsys)
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        assert run("serve", "--dir", tmp_path, "--out", out, "--port", port) == 2
        assert str(port) in _error(capsys)


def test_export_to_stdout_writes_utf8_bytes_whatever_the_locale(tmp_path, write_family, monkeypatch):
    import io
    import sys

    write_family(tmp_path, "a:\n  name: {given: Zoë, surname: Ågren}\n")
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252", newline="\r\n"))
    assert run("export-gedcom", "--dir", tmp_path) == 0
    sys.stdout.flush()
    data = raw.getvalue()
    assert "Zoë /Ågren/".encode() in data and b"\r\n" not in data


def test_export_reports_an_unreadable_set_aside_file(tmp_path, write_family, capsys):
    write_family(tmp_path, "a:\n  name: {given: A}\n")
    (tmp_path / "archive").mkdir()
    (tmp_path / "archive" / "gedcom-extra.yml").write_bytes(b"a: \xff\n")
    capsys.readouterr()
    assert run("export-gedcom", "--dir", tmp_path) == 2
    assert "gedcom-extra.yml" in _error(capsys)

def test_build_refuses_an_out_folder_that_would_delete_the_data(tmp_path, write_family):
    # A build clears data/, tree/, people/ and the like inside --out; the data folder must never be one of them.
    for name in ("data", "tree", "people", "p"):
        root = tmp_path / name / name
        write_family(root, "a:\n  name: {given: A}\n")
        assert main(["build", "--dir", str(root), "--out", str(tmp_path / name)]) == 2
        assert (root / "family.yml").exists() and (root / "site.yml").exists()


def test_build_refuses_to_clear_folders_it_did_not_write(tmp_path, write_family, capsys):
    root = tmp_path / "fam"
    write_family(root, "a:\n  name: {given: A}\n")
    out = tmp_path / "hugo"
    (out / "data").mkdir(parents=True)
    (out / "data" / "menu.toml").write_text("x", encoding="utf-8")
    capsys.readouterr()
    assert main(["build", "--dir", str(root), "--out", str(out)]) == 2
    assert (out / "data" / "menu.toml").exists()
    assert "data" in capsys.readouterr().err


def test_build_keeps_unrelated_files_and_rebuilds_its_own_output(tmp_path, write_family):
    root = tmp_path / "fam"
    write_family(root, "a:\n  name: {given: A}\n")
    out = tmp_path / "site"
    out.mkdir()
    (out / "CNAME").write_text("family.example.org\n", encoding="utf-8")
    assert main(["build", "--dir", str(root), "--out", str(out)]) == 0
    assert main(["build", "--dir", str(root), "--out", str(out)]) == 0  # its own output may be cleared
    assert (out / "CNAME").read_text(encoding="utf-8") == "family.example.org\n"
    assert (out / "index.html").exists()


def test_build_still_clears_output_written_before_the_marker_existed(tmp_path, write_family):
    root = tmp_path / "fam"
    write_family(root, "a:\n  name: {given: A}\n")
    out = tmp_path / "out"
    assert main(["build", "--dir", str(root), "--out", str(out)]) == 0
    (out / ".cronicl-build").unlink()  # an output folder from an older version has no marker
    assert main(["build", "--dir", str(root), "--out", str(out)]) == 0


def _fail_midway(monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("cronicl.site.render._write_noindex_files", boom)  # runs after the folders are written


def test_a_build_that_fails_midway_does_not_lock_its_output_folder(tmp_path, write_family, monkeypatch):
    root = tmp_path / "fam"
    write_family(root, "a:\n  name: {given: A}\n")
    out = tmp_path / "out"
    with monkeypatch.context() as patch:
        _fail_midway(patch)
        assert main(["build", "--dir", str(root), "--out", str(out)]) != 0
    assert (out / ".cronicl-build").is_file()
    assert main(["build", "--dir", str(root), "--out", str(out)]) == 0


def test_a_failed_rebuild_of_output_from_before_the_marker_does_not_lock_it(tmp_path, write_family, monkeypatch):
    root = tmp_path / "fam"
    write_family(root, "a:\n  name: {given: A}\n")
    out = tmp_path / "out"
    assert main(["build", "--dir", str(root), "--out", str(out)]) == 0
    (out / ".cronicl-build").unlink()
    with monkeypatch.context() as patch:
        _fail_midway(patch)
        assert main(["build", "--dir", str(root), "--out", str(out)]) != 0
    assert main(["build", "--dir", str(root), "--out", str(out)]) == 0


def test_build_still_refuses_a_folder_it_did_not_write_and_leaves_no_marker(tmp_path, write_family):
    root = tmp_path / "fam"
    write_family(root, "a:\n  name: {given: A}\n")
    out = tmp_path / "hugo"
    (out / "data").mkdir(parents=True)
    assert main(["build", "--dir", str(root), "--out", str(out)]) == 2
    assert not (out / ".cronicl-build").exists()


def test_init_never_overwrites_an_existing_family(tmp_path):
    (tmp_path / "family.yml").write_text("a:\n  name: {given: A}\n", encoding="utf-8")
    (tmp_path / "family.schema.json").write_text("{}", encoding="utf-8")
    assert main(["init", "--dir", str(tmp_path)]) == 0
    assert (tmp_path / "family.yml").read_text(encoding="utf-8") == "a:\n  name: {given: A}\n"
    assert (tmp_path / "family.schema.json").read_text(encoding="utf-8") == "{}"
    assert (tmp_path / "site.yml").is_file()


def test_init_does_not_add_family_yml_next_to_a_family_folder(tmp_path):
    (tmp_path / "family").mkdir()
    (tmp_path / "family" / "a.yml").write_text("a:\n  name: {given: A}\n", encoding="utf-8")
    assert main(["init", "--dir", str(tmp_path)]) == 0
    assert not (tmp_path / "family.yml").exists()
    assert main(["check", "--dir", str(tmp_path)]) == 0


def test_build_does_not_treat_a_folder_with_two_generated_files_as_its_own(tmp_path, write_family):
    root = tmp_path / "fam"
    write_family(root, "a:\n  name: {given: A}\n")
    out = tmp_path / "other"
    (out / "data").mkdir(parents=True)
    (out / "data" / "keep.txt").write_text("x", encoding="utf-8")
    (out / "viewer.js").write_text("", encoding="utf-8")
    (out / "layout.json").write_text("{}", encoding="utf-8")
    assert main(["build", "--dir", str(root), "--out", str(out)]) == 2
    assert (out / "data" / "keep.txt").exists()


def test_build_refuses_when_a_data_file_is_a_link_into_the_output(tmp_path, write_family):
    root = tmp_path / "fam"
    write_family(root, "a:\n  name: {given: A}\n")
    out = tmp_path / "out"
    assert main(["build", "--dir", str(root), "--out", str(out)]) == 0
    real = root / "family.yml"
    (out / "data").mkdir(exist_ok=True)
    moved = out / "data" / "family.yml"
    real.rename(moved)
    real.symlink_to(moved)
    assert main(["build", "--dir", str(root), "--out", str(out)]) == 2
    assert moved.exists()
