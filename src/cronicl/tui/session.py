"""Edits made in the TUI wait here until the owner confirms them: the texts as loaded, the texts as edited, the checks
on the edited texts, the diff, and the one place anything is written."""
from __future__ import annotations

import difflib
import hashlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ..core.safewrite import write_files
from ..core.sourcecheck import media_files
from ..core.yamltext import load_text
from .model import ON_DISK, Family, read_disk

SITE_FILE, SOURCES_FILE = "site.yml", "sources.yml"  # the texts besides the family files that an edit can stage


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


@dataclass
class Snapshot:
    """What was staged at one moment, so a refused step can be taken back."""

    staged: dict[str, str]
    extra: dict[str, str]
    blobs: dict[str, bytes]


def _size(count: int) -> str:
    if count < 1000:
        return f"{count} bytes"
    return f"{count / 1000:.1f} KB" if count < 1_000_000 else f"{count / 1_000_000:.1f} MB"


def _stamp(path: Path) -> str | None:
    """The sha256 of a file's bytes, or None when it is not a file. Only the content counts, so a plain `touch` (a sync
    tool, a checkout) does not make a file look changed."""
    try:
        return _hash(path.read_bytes()) if path.is_file() else None
    except OSError:
        return None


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
        # site.yml and sources.yml are staged beside the family files, but are not family files (`staged` names those only)
        self.extra_loaded: dict[str, str] = {}
        self.sources_unreadable = False  # sources.yml is there but cannot be read: the family reports it
        for name in (SITE_FILE, SOURCES_FILE):
            path = self.data_dir / name
            if path.is_file():
                try:
                    data = path.read_bytes()
                    stamps[name] = _hash(data)
                    self.extra_loaded[name] = data.decode("utf-8")
                except (OSError, UnicodeDecodeError):
                    if name == SITE_FILE:
                        raise
                    self.sources_unreadable = True
                    stamps.setdefault(name, None)  # unreadable: nothing to compare, but not "new on disk" either
        self.extra: dict[str, str] = dict(self.extra_loaded)
        self.blobs: dict[str, bytes] = {}  # documents to copy in, by path under the data folder: new files only
        self.stamps: dict[str, str | None] = dict(stamps)
        self._rebuild()

    def _rebuild(self) -> None:
        self.family = self._family()
        tree = self.family.tree
        # A document that no record names (its line was deleted, or is being retyped) is kept for when one does again,
        # but is not written: `live_blobs` are the ones a commit copies.
        self._named = media_files(tree) if self.blobs and tree.people and not tree.sources_broken else None
        if self.on_change:
            self.on_change()

    @property
    def live_blobs(self) -> dict[str, bytes]:
        """The staged documents that a record names."""
        if self._named is None:
            return self.blobs
        return {n: b for n, b in self.blobs.items() if n.removeprefix("media/") in self._named}

    def _family(self) -> Family:
        media = frozenset(name.removeprefix("media/") for name in self.blobs)
        sources = ON_DISK if self.sources_unreadable else self.extra.get(SOURCES_FILE)
        return Family(self.data_dir, self.extra.get(SITE_FILE), self.staged, self.today, sources_text=sources, pending_media=media)

    # ---- staging --------------------------------------------------------------------------------------------------
    @property
    def changed(self) -> bool:
        return bool(self.changed_names())

    def stage(self, name: str, text: str) -> None:
        """Stage new text for a file. Text that is not YAML a family can be read from is refused, and nothing changes."""
        result = load_text(text)
        if result.error:
            raise Unreadable(f"that edit would leave {name} unreadable ({result.error}); nothing was changed")
        self.staged[name] = text
        self._rebuild()

    def stage_plan(self, changes: dict[Path, str | bytes]) -> None:
        """Stage what a `sourceedit` plan changes: the text of a family file, site.yml or sources.yml, and the documents
        it would copy into `media/`. Text that cannot be read is refused, and nothing changes."""
        texts, blobs = {}, {}
        for path, content in changes.items():
            name = Path(path).relative_to(self.data_dir).as_posix()
            if isinstance(content, bytes):
                blobs[name] = content
                continue
            result = load_text(content)
            if result.error:
                raise Unreadable(f"that edit would leave {name} unreadable ({result.error}); nothing was changed")
            texts[name] = content
        for name, text in texts.items():
            (self.extra if name in (SITE_FILE, SOURCES_FILE) else self.staged)[name] = text
        self.blobs.update(blobs)
        self._rebuild()

    def pending(self, path: Path) -> bytes | None:
        """The bytes of a document that is staged to be copied to `path`, or None."""
        try:
            return self.blobs.get(Path(path).relative_to(self.data_dir).as_posix())
        except ValueError:
            return None  # not under the data folder

    def text_of(self, path: Path) -> str:
        """The staged text of a file under the data folder (what is on disk for a file nothing staged), "" when absent."""
        name = Path(path).relative_to(self.data_dir).as_posix()
        if name in self.staged:
            return self.staged[name]
        if name in (SITE_FILE, SOURCES_FILE):
            return self.extra.get(name, "")
        return path.read_bytes().decode("utf-8") if path.is_file() else ""

    def snapshot(self) -> Snapshot:
        return Snapshot(dict(self.staged), dict(self.extra), dict(self.blobs))

    def restore(self, snapshot: Snapshot) -> None:
        """Put everything staged back as it was when `snapshot` was taken."""
        self.staged, self.extra, self.blobs = dict(snapshot.staged), dict(snapshot.extra), dict(snapshot.blobs)
        self._rebuild()

    def discard(self) -> None:
        self.staged, self.extra, self.blobs = dict(self.loaded), dict(self.extra_loaded), {}
        self._rebuild()

    def changed_names(self) -> list[str]:
        """What a commit writes, in the order it writes it: documents first, then sources.yml and site.yml, then the
        family files, so that a write cut short leaves an unused file or source rather than a citation of nothing."""
        names = [n for n, t in self.staged.items() if self.loaded.get(n) != t]
        names += [n for n, t in self.extra.items() if self.extra_loaded.get(n) != t]
        names += list(self.live_blobs)

        def rank(name: str) -> tuple:
            return (0 if name in self.blobs else 1 if name == SOURCES_FILE else 2 if name == SITE_FILE else 3, name)

        return sorted(names, key=rank)

    def diff(self) -> list[FileDiff]:
        out = []
        for name in self.changed_names():
            if name in self.blobs:
                out.append(FileDiff(name, f"+++ b/{name}\n+(new file, {_size(len(self.blobs[name]))})\n"))
                continue
            before, after = (self.extra_loaded, self.extra) if name in self.extra or name in self.extra_loaded else (self.loaded, self.staged)
            old = before.get(name, "").splitlines(keepends=True)
            new = after[name].splitlines(keepends=True)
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
        for name in dict.fromkeys([*names, SITE_FILE, SOURCES_FILE]):  # what the changes were checked against counts too
            path = self.data_dir / name
            if name in self.stamps:
                if _stamp(path) != self.stamps[name]:
                    stale.append(name)
            elif path.exists():
                stale.append(name)
        if stale:
            raise DiskChanged(stale)
        data = {name: self._bytes_of(name) for name in names}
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

    def _bytes_of(self, name: str) -> bytes:
        if name in self.blobs:
            return self.blobs[name]
        return (self.extra[name] if name in self.extra else self.staged[name]).encode("utf-8")

    def _settle(self, data: dict[str, bytes]) -> bool:
        """Mark every file that now holds the staged bytes as written: no longer pending, and not changed on disk on a
        retry. Returns whether there was one."""
        settled = [name for name, blob in data.items() if _stamp(self.data_dir / name) == _hash(blob)]
        for name in settled:
            self._mark_written(name, data[name])
        return bool(settled)

    def _mark_written(self, name: str, data: bytes) -> None:
        """`name` now holds `data` on disk: it is no longer pending, and must not look changed on disk on a retry."""
        if name in self.blobs:
            del self.blobs[name]
        elif name in self.extra:
            self.extra_loaded[name] = self.extra[name]
        else:
            self.loaded[name] = self.staged[name]
        self.stamps[name] = _hash(data)
