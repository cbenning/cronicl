"""Edits made in the TUI wait here until the owner confirms them: the texts as loaded, the texts as edited, the checks
on the edited texts, the diff, and the one place anything is written."""
from __future__ import annotations

import difflib
import hashlib
import os
import secrets
import shutil
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ..core.yamltext import load_text
from .model import Family, read_disk


class DiskChanged(Exception):
    """A file was changed by something else after it was loaded; nothing was written."""

    def __init__(self, names: list[str]) -> None:
        super().__init__("changed on disk: " + ", ".join(names))
        self.names = names


class Unreadable(Exception):
    """The edited text cannot be read as a family file; nothing was written."""


class PartialWrite(OSError):
    """Some files were written before one could not be. The written ones are no longer pending; the rest stay staged."""

    def __init__(self, written: list[str], failed: list[str], cause: BaseException) -> None:
        super().__init__(f"wrote {', '.join(written)}; could not write {', '.join(failed)}: {cause}")
        self.written, self.failed, self.cause = written, failed, cause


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


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _write_temp(target: Path, data: bytes) -> str:
    """Write `data` to a new temp file beside `target` and return its path. The temp file gets `target`'s mode, or for a
    new file 0o666 less the umask (as any new file would), not the 0600 of mkstemp."""
    target.parent.mkdir(parents=True, exist_ok=True)
    exists = target.exists()
    while True:
        temp = str(target.parent / f".{target.name}.{secrets.token_hex(4)}")
        try:
            # an existing file's content may be private, so its temp starts at 0600 until its own mode is copied over
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600 if exists else 0o666)
            break
        except FileExistsError:
            continue
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if exists:
            shutil.copymode(target, temp)
    except BaseException:
        _unlink(temp)
        raise
    return temp


def _sync_folder(folder: Path) -> None:
    """Make a rename in `folder` survive a crash. Some systems cannot open or fsync a folder; that is not an error."""
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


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
        """Write every changed file; refuse (writing nothing) if any file changed on disk, is read-only, or the result is
        unreadable. Every temp file is written before any file is replaced, so a failure while preparing writes nothing.
        If a replace still fails midway, PartialWrite names the files that were written; those are no longer pending.
        If everything was written but reading it back fails, ReloadFailed is raised instead."""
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
        targets = [Path(os.path.realpath(self.data_dir / name)) for name in names]  # a symlinked file is written through
        for name, target in zip(names, targets):
            if target.exists() and not os.access(target, os.W_OK):
                raise PermissionError(f"{name} is read-only")
        data = {name: self.staged[name].encode("utf-8") for name in names}
        temps: list[str] = []
        try:
            for name, target in zip(names, targets):
                temps.append(_write_temp(target, data[name]))
        except BaseException:
            for temp in temps:
                _unlink(temp)
            raise
        written: list[str] = []
        try:
            for name, target, temp in zip(names, targets, temps):
                os.replace(temp, target)
                written.append(name)
                _sync_folder(target.parent)
        except BaseException as exc:
            for temp in temps[len(written):]:
                _unlink(temp)
            if not written:
                raise
            for name in written:
                self._mark_written(name, data[name])
            if self.on_change:
                self.on_change()
            if isinstance(exc, Exception):
                raise PartialWrite(written, names[len(written):], exc) from exc
            raise
        for name in names:
            self._mark_written(name, data[name])
        try:
            self.reload()
        except (OSError, UnicodeDecodeError) as exc:
            if self.on_change:
                self.on_change()
            raise ReloadFailed(f"the changes were written, but reading the files back failed: {exc}") from exc

    def _mark_written(self, name: str, data: bytes) -> None:
        """`name` now holds `data` on disk: it is no longer pending, and must not look changed on disk on a retry."""
        self.loaded[name] = self.staged[name]
        self.stamps[name] = _hash(data)

    @staticmethod
    def _write(path: Path, text: str) -> None:
        """Replace one file atomically with `text`, through a symlink (the link stays) and keeping the file's mode."""
        path = Path(os.path.realpath(path))
        if path.exists() and not os.access(path, os.W_OK):
            raise PermissionError(f"{path.name} is read-only")
        temp = _write_temp(path, text.encode("utf-8"))
        try:
            os.replace(temp, path)
        except BaseException:
            _unlink(temp)
            raise
        _sync_folder(path.parent)
