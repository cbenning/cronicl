"""Writing several files as one change: every text is checked and every file prepared before any file is replaced.

The CLI's writes (`edit`, `rename`, `new`, `import-gedcom`) and the TUI's save go through `write_files`. Each new text
is parsed again before anything touches the disk, so an emitter or editor bug is refused instead of leaving an
unreadable family file. Each file is written to a temporary file beside it and then moved over the old one, so a crash
leaves either the old file or the new one, never half of one. Nothing is moved into place until every temporary file
has been written, so a failure while preparing writes nothing.

The moves themselves cannot be made one step: if one fails after another has happened (a file locked or read-only
since the check, a full disk, a crash), the files already moved keep their new text and `PartialWrite` names them.
"""
from __future__ import annotations

import os
import secrets
import shutil
from pathlib import Path

from .edit import EditError
from .yamltext import Mapping, load_text


def _names(paths: list[Path]) -> str:
    return ", ".join(p.name for p in paths)


class PartialWrite(EditError):
    """Some files were replaced before one could not be. `written` keep their new text; `failed` were not written."""

    def __init__(self, written: list[Path], failed: list[Path], cause: OSError) -> None:
        super().__init__(f"wrote {_names(written)} but could not replace {_names(failed)}: {cause.strerror or cause}")
        self.written, self.failed, self.cause = written, failed, cause


def _has_records(data: bytes) -> bool:
    result = load_text(data.decode("utf-8", errors="replace"))
    return result.error is None and isinstance(result.data, Mapping) and bool(result.data)


def _check(path: Path, text: str, old: bytes | None) -> None:
    """Refuse text that does not read back as a mapping of records, or that empties a file that had records."""
    result = load_text(text)
    if result.error is not None or not isinstance(result.data, Mapping):
        reason = result.error or "it would not be a mapping of records"
        raise EditError(f"refusing to write {path.name}: the result could not be read back ({reason}); nothing was written")
    if not result.data and old is not None and _has_records(old):
        raise EditError(f"refusing to write {path.name}: it would remove every record in it; nothing was written")


def _temp_beside(path: Path, data: bytes) -> Path:
    """Write `data` to a new hidden file next to `path`. It is made like `path`: an existing file's private content
    stays at 0600 until the file's own mode is copied over; a new file gets what any new file would (the umask)."""
    exists = path.exists()
    while True:
        temp = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
        try:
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
            shutil.copymode(path, temp)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return temp


def _sync_dir(folder: Path) -> None:
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return  # not possible on every platform (Windows); the replace itself is still atomic
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_files(changes: dict[Path, str | bytes]) -> None:
    """Write every file in `changes` whose content differs from what is on disk.

    Text (str) must read back as a YAML mapping and is written as UTF-8 exactly as given (line endings and a BOM are
    the caller's: the editors keep the file's own). Bytes are written as they are, unchecked. A symlinked file is
    written through and the link stays; an existing file keeps its mode; a file whose content would not change is not
    touched. Raises `EditError` when a text does not read back, would empty a file that had records, a file is
    read-only, or a temporary file cannot be written: in each case no file has changed. Raises `PartialWrite` when a
    replace fails after another succeeded.
    """
    staged: list[tuple[Path, Path, bytes]] = []  # (path as given, the file it resolves to, new bytes)
    for given, content in changes.items():
        path = Path(given)
        target = Path(os.path.realpath(path))
        old = target.read_bytes() if target.is_file() else None
        data = content.encode("utf-8") if isinstance(content, str) else content
        if isinstance(content, str):
            _check(path, content, old)
        if data == old:
            continue
        if target.exists() and not os.access(target, os.W_OK):
            raise EditError(f"{path.name} is read-only; nothing was written")
        staged.append((path, target, data))
    temps: list[Path] = []
    try:
        for _, target, data in staged:
            target.parent.mkdir(parents=True, exist_ok=True)
            temps.append(_temp_beside(target, data))
    except BaseException as exc:
        for temp in temps:
            temp.unlink(missing_ok=True)
        if isinstance(exc, OSError):
            raise EditError(f"cannot write {exc.filename or 'a file'}: {exc.strerror or exc}; nothing was written") from None
        raise
    done: list[tuple[Path, Path]] = []
    try:
        for (path, target, _), temp in zip(staged, temps):
            os.replace(temp, target)
            done.append((path, target))
    except BaseException as exc:
        for temp in temps[len(done):]:
            temp.unlink(missing_ok=True)
        if not isinstance(exc, OSError):
            raise
        if not done:
            raise EditError(f"cannot replace {staged[0][0].name}: {exc.strerror or exc}; nothing was written") from None
        raise PartialWrite([path for path, _ in done], [path for path, _, _ in staged[len(done):]], exc) from None
    finally:
        for folder in {target.parent for _, target in done}:
            _sync_dir(folder)
