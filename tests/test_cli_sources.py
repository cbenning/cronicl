"""The evidence commands as the owner types them."""
import json

from cronicl.cli import main
from cronicl.core.store import load_tree

FAMILY = (
    "ada:\n  name: {given: Ada, surname: Lovelace}\n  birth: {date: 1815-12-10, place: London}\n  death: 1852-11-27\n"
    "  events:\n    - {type: residence, date: 1840}\n    - {type: residence, date: 1850}\n"
    "will:\n  name: {given: William, surname: King}\n"
    "ada + will:\n  events:\n    - {type: marriage, date: 1835}\n"
)


def run(*argv):
    return main([str(a) for a in argv])


def folder(tmp_path, write, sources=None):
    write(tmp_path, "family.yml", FAMILY)
    write(tmp_path, "site.yml", "title: T\nschema_version: 4\n")
    if sources:
        write(tmp_path, "sources.yml", sources)
    return tmp_path


def test_source_add_previews_then_writes(tmp_path, write, capsys):
    folder(tmp_path, write)
    assert run("source", "add", "1851 Census", "-C", tmp_path, "--author", "Clerk") == 0
    out = capsys.readouterr().out
    assert "+++ b/sources.yml" in out and "dry run" in out and not (tmp_path / "sources.yml").exists()
    assert run("source", "add", "1851 Census", "-C", tmp_path, "--author", "Clerk", "-a") == 0
    assert load_tree(tmp_path)[0].sources["1851-census"].author == "Clerk"


def test_cite_writes_citations_and_check_stays_quiet(tmp_path, write, capsys):
    folder(tmp_path, write, "census:\n  title: Census\n")
    assert run("cite", "census", "ada.birth", "ada.residence:2", "--page", "folio 3", "-C", tmp_path, "-a") == 0
    tree, _ = load_tree(tmp_path)
    assert [c.page for c in tree.people["ada"].birth.citations] == ["folio 3"]
    assert [c.source for c in tree.people["ada"].events[1].citations] == ["census"]
    assert run("check", "-C", tmp_path) == 0


def test_cite_new_makes_and_cites_a_source(tmp_path, write):
    folder(tmp_path, write)
    assert run("cite", "ada.death", "--new", "Death certificate", "--link", "https://example.org/d", "--page", "9", "-C", tmp_path, "-a") == 0
    tree, _ = load_tree(tmp_path)
    assert tree.people["ada"].death.citations[0].source == "death-certificate"
    assert tree.sources["death-certificate"].links[0].url == "https://example.org/d"


def test_cite_refuses_bad_forms_without_writing(tmp_path, write, capsys):
    folder(tmp_path, write, "census:\n  title: C\n")
    before = (tmp_path / "family.yml").read_text()
    assert run("cite", "census", "-C", tmp_path, "-a") == 2
    assert run("cite", "census", "ada.baptism", "-C", tmp_path, "-a") == 2
    assert run("cite", "ghost", "ada.birth", "-C", tmp_path, "-a") == 2
    assert run("cite", "census", "ada.birth", "--link", "https://x.org", "-C", tmp_path, "-a") == 2
    assert run("cite", "a", "b", "--new", "T", "-C", tmp_path, "-a") == 2
    assert "baptism" in capsys.readouterr().err and (tmp_path / "family.yml").read_text() == before


def test_attach_copies_and_lists_a_file(tmp_path, write, capsys):
    folder(tmp_path / "f", write)
    photo = tmp_path / "ada.jpg"
    photo.write_bytes(b"jpeg")
    assert run("attach", "ada", photo, "--title", "Portrait", "-C", tmp_path / "f", "-a") == 0
    assert (tmp_path / "f" / "media" / "ada" / "ada.jpg").read_bytes() == b"jpeg"
    assert load_tree(tmp_path / "f")[0].people["ada"].media[0].title == "Portrait"
    assert run("attach", "ada", photo, "-C", tmp_path / "f", "-a") == 0
    assert "already has" in capsys.readouterr().out


def test_source_list_and_show(tmp_path, write, capsys):
    folder(tmp_path, write, "census:\n  title: Census\n  files: [c.pdf]\nidle:\n  title: Idle\n")
    assert run("cite", "census", "ada.birth", "--page", "7", "-C", tmp_path, "-a") == 0
    capsys.readouterr()
    assert run("source", "list", "-C", tmp_path) == 0
    out = capsys.readouterr().out
    assert "census" in out and "cited 1x" in out and "idle" in out and "unused" in out
    assert run("source", "list", "--unused", "--format", "json", "-C", tmp_path) == 0
    assert [row["id"] for row in json.loads(capsys.readouterr().out)] == ["idle"]
    assert run("source", "show", "census", "-C", tmp_path) == 0
    shown = capsys.readouterr().out
    assert "file: c.pdf  (not found under media/)" in shown and "ada.birth  family.yml:3  7" in shown
    assert run("source", "show", "ghost", "-C", tmp_path) == 2


def test_show_lists_each_facts_citations_and_media(tmp_path, write, capsys):
    folder(tmp_path, write, "census:\n  title: Census\n  files: [c.pdf]\n")
    assert run("cite", "census", "ada.birth", "ada.residence:1", "ada + will.marriage", "--page", "7", "-C", tmp_path, "-a") == 0
    assert run("attach", "ada", "https://example.org/a", "--title", "Page", "-C", tmp_path, "-a") == 0
    capsys.readouterr()
    assert run("show", "ada", "-C", tmp_path) == 0
    out = capsys.readouterr().out
    assert out.count("cite: Census, 7  [c.pdf]") == 3
    assert "media: https://example.org/a  Page" in out
    assert out.index("born:") < out.index("cite:") < out.index("died:")


def test_show_lists_a_couple_records_media(tmp_path, write, capsys):
    folder(tmp_path, write)
    assert run("attach", "ada + will", "https://example.org/wedding", "-C", tmp_path, "-a") == 0
    capsys.readouterr()
    for who in ("ada", "will"):
        assert run("show", who, "-C", tmp_path) == 0
        assert "media: https://example.org/wedding" in capsys.readouterr().out


def test_source_show_counts_every_citation_and_numbers_repeated_facts(tmp_path, write, capsys):
    folder(tmp_path, write, "census:\n  title: Census\n")
    for page in ("1", "2"):
        assert run("cite", "census", "ada.birth", "--page", page, "-C", tmp_path, "-a") == 0
    assert run("cite", "census", "ada.residence:2", "ada + will.marriage", "--page", "a\nb", "-C", tmp_path, "-a") == 0
    capsys.readouterr()
    assert run("source", "show", "census", "-C", tmp_path) == 0
    out = capsys.readouterr().out
    assert "cited by 4:" in out and "ada.residence:2  " in out and "ada + will.marriage  " in out and "a b" in out
    assert run("source", "list", "-C", tmp_path) == 0
    assert "cited 4x" in capsys.readouterr().out
