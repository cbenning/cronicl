"""Writing several files as one change: every text is checked first, then all of them are written or none.

The CLI's writes (`edit`, `rename`, `new`, `import-gedcom`) go through `write_files`. Each new text is parsed again
before anything touches the disk, so an emitter or editor bug is refused instead of leaving an unreadable family file.
Each file is written to a temporary file beside it and then moved over the old one, so a crash leaves either the old
file or the new one, never half of one. Nothing is moved into place until every temporary file has been written.
"""
from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path

from .edit import EditError
from .yamltext import Mapping, load_text


def _check(path: Path, text: str) -> None:
    result = load_text(text)
    if result.error is not None or not isinstance(result.data, Mapping):
        reason = result.error or "it would not be a mapping of records"
        raise EditError(f"refusing to write {path.name}: the result could not be read back ({reason}); nothing was written")


def _temp_beside(path: Path, data: bytes) -> Path:
    """Write `data` to a new hidden file next to `path` (created with the umask's mode, as any new file would be)."""
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o666)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists():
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
    """Write every file in `changes`, or none of them.

    Text (str) must read back as a YAML mapping and is written as UTF-8 exactly as given (line endings and a BOM are
    the caller's: the editors keep the file's own). Bytes are written as they are, unchecked. A symlinked file is
    written through and the link stays; an existing file keeps its mode. Raises `EditError` when a text does not read
    back, a file is read-only, or a temporary file cannot be written; in each case no file has changed.
    """
    staged: list[tuple[Path, bytes]] = []
    for path, content in changes.items():
        if isinstance(content, str):
            _check(Path(path), content)
            content = content.encode("utf-8")
        target = Path(os.path.realpath(path))
        if target.exists() and not os.access(target, os.W_OK):
            raise EditError(f"{Path(path).name} is read-only; nothing was written")
        staged.append((target, content))
    temps: list[tuple[Path, Path]] = []
    try:
        for target, data in staged:
            target.parent.mkdir(parents=True, exist_ok=True)
            temps.append((_temp_beside(target, data), target))
    except OSError as exc:
        for temp, _ in temps:
            temp.unlink(missing_ok=True)
        raise EditError(f"cannot write {exc.filename or 'a file'}: {exc.strerror or exc}; nothing was written") from None
    done: list[Path] = []
    for index, (temp, target) in enumerate(temps):
        try:
            os.replace(temp, target)
        except OSError as exc:
            for left, _ in temps[index:]:
                left.unlink(missing_ok=True)
            written = ", ".join(p.name for p in done) or "none"
            raise EditError(f"cannot replace {target.name}: {exc.strerror or exc} (already written: {written})") from None
        done.append(target)
    for folder in {target.parent for target in done}:
        _sync_dir(folder)
