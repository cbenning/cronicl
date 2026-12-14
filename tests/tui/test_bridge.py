"""The TUI runs the CLI's command functions; an error that the command line reports must be reported, not raised."""
from cronicl import cli
from cronicl.tui import bridge

GED = "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n0 @I1@ INDI\n1 NAME Ada /Lovelace/\n0 TRLR\n"


def test_a_refused_write_comes_back_as_a_status_and_a_message(tmp_path):
    (tmp_path / "family.yml").write_text("# empty\n", encoding="utf-8")
    (tmp_path / "site.yml").write_text("title: T\nschema_version: 3\n", encoding="utf-8")
    (tmp_path / "archive").write_text("not a folder", encoding="utf-8")  # the archive cannot be written
    ged = tmp_path / "in.ged"
    ged.write_text(GED, encoding="utf-8")
    code, text = bridge.call(cli.cmd_import, file=str(ged), dir=str(tmp_path), apply=True)
    assert code == 2 and "nothing was written" in text
    assert (tmp_path / "family.yml").read_text(encoding="utf-8") == "# empty\n"
