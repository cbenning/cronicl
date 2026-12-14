"""Edits made in the TUI wait here until the owner confirms them: the texts as loaded, the texts as edited, the checks
on the edited texts, the diff, and the one place anything is written."""
from __future__ import annotations

import difflib
import hashlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ..core.safewrite import write_files
from ..core.yamltext import load_text
from .model import Family, read_disk


class DiskChanged(Exception):
    """A file was changed by something else after it was loaded; nothing was written."""

    def __init__(self, names: list[str]) -> None:
        super().__init__("changed on disk: " + ", ".join(names))
        self.names = names


class Unreadable(Exception):
    """The edited text cannot be read as a family file; nothing was written."""


class ReloadFailed(Exception):
    """Every change was written, but reading the files back afterwards failed."""


@dataclass
class FileDiff:
    name: str
    text: str  # a unified diff


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _stamp(path: Path) -> str | None:
    """The sha256 of a file's bytes, or None when it is not a file. Only the content counts, so a plain `touch` (a sync
    tool, a checkout) does not make a file look changed."""
    return _hash(path.read_bytes()) if path.is_file() else None


class Session:
    def __init__(self, data_dir: Path, today: date | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.today = today
        self.on_change = None  # called with no arguments after every stage, discard and commit
        self.reload()

    # ---- loading --------------------------------------------------------------------------------------------------
    def reload(self) -> None:
        """Read everything from disk again; staged changes are dropped."""
        stamps: dict[str, str] = {}
        self.site_text, files = read_disk(self.data_dir, stamps=stamps)
        self.loaded: dict[str, str] = dict(files)
        self.staged: dict[str, str] = dict(files)
        self.stamps: dict[str, str | None] = dict(stamps)
        self._rebuild()

    def _rebuild(self) -> None:
        self.family = Family(self.data_dir, self.site_text, self.staged, self.today)
        if self.on_change:
            self.on_change()

    # ---- staging --------------------------------------------------------------------------------------------------
    @property
    def changed(self) -> bool:
        return any(self.staged.get(name) != text for name, text in self.loaded.items()) or any(name not in self.loaded for name in self.staged)

    def stage(self, name: str, text: str) -> None:
        """Stage new text for a file. Text that is not YAML a family can be read from is refused, and nothing changes."""
        result = load_text(text)
        if result.error:
            raise Unreadable(f"that edit would leave {name} unreadable ({result.error}); nothing was changed")
        self.staged[name] = text
        self._rebuild()

    def snapshot(self) -> dict[str, str]:
        return dict(self.staged)

    def restore(self, snapshot: dict[str, str]) -> None:
        """Put the staged texts back as they were when `snapshot` was taken."""
        self.staged = dict(snapshot)
        self._rebuild()

    def discard(self) -> None:
        self.staged = dict(self.loaded)
        self._rebuild()

    def changed_names(self) -> list[str]:
        return sorted(n for n, t in self.staged.items() if self.loaded.get(n) != t)

    def diff(self) -> list[FileDiff]:
        out = []
        for name in self.changed_names():
            old = self.loaded.get(name, "").splitlines(keepends=True)
            new = self.staged[name].splitlines(keepends=True)
            lines = difflib.unified_diff(old, new, fromfile=f"a/{name}", tofile=f"b/{name}", n=3)
            out.append(FileDiff(name, "".join(line if line.endswith("\n") else line + "\n" for line in lines).replace("\r\n", "\n")))
        return out

    # ---- writing --------------------------------------------------------------------------------------------------
    def commit(self) -> None:
        """Write every changed file through `write_files`: refuse (writing nothing) if any file changed on disk, is
        read-only, or the result is unreadable. If a replace fails midway, `PartialWrite` names the files written; those
        (and any file that reached the disk before an interrupt) are no longer pending. If everything was written but
        reading it back fails, ReloadFailed is raised instead."""
        names = self.changed_names()
        if any(i.code == "E-BAD-FAMILY" for i in self.family.issues):
            raise Unreadable("the edited text cannot be read as a family file")
        stale = []
        for name in names:
            path = self.data_dir / name
            if name in self.stamps:
                if _stamp(path) != self.stamps[name]:
                    stale.append(name)
            elif path.exists():
                stale.append(name)
        if stale:
            raise DiskChanged(stale)
        data = {name: self.staged[name].encode("utf-8") for name in names}
        try:
            write_files({self.data_dir / name: data[name] for name in names})
        except BaseException:
            if self._settle(data) and self.on_change:
                self.on_change()
            raise
        self._settle(data)
        try:
            self.reload()
        except (OSError, UnicodeDecodeError) as exc:
            if self.on_change:
                self.on_change()
            raise ReloadFailed(f"the changes were written, but reading the files back failed: {exc}") from exc

    def _settle(self, data: dict[str, bytes]) -> bool:
        """Mark every file that now holds the staged bytes as written: no longer pending, and not changed on disk on a
        retry. Returns whether there was one."""
        settled = [name for name, blob in data.items() if _stamp(self.data_dir / name) == _hash(blob)]
        for name in settled:
            self._mark_written(name, data[name])
        return bool(settled)

    def _mark_written(self, name: str, data: bytes) -> None:
        """`name` now holds `data` on disk: it is no longer pending, and must not look changed on disk on a retry."""
        self.loaded[name] = self.staged[name]
        self.stamps[name] = _hash(data)
