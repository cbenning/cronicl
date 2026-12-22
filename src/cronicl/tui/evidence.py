"""The glue between the screens and the evidence plans of `core.sourceedit`, and the system opener."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from ..core.edit import EditError
from ..core.media import resolve, safe_relative
from ..core.recordedit import EditRefused
from ..core.sourceedit import Plan, Workspace
from ..core.sources import is_url
from .session import Session, Unreadable


def workspace(session: Session) -> Workspace:
    """The folder as the session holds it: staged texts, and documents waiting to be copied."""
    family = session.family
    return Workspace(session.data_dir, family.tree, family.issues, session.text_of, session.pending)


def stage(app, build) -> Plan | None:
    """Make the plan `build(workspace)` returns and stage what it changes. On a refusal the app says why, nothing is
    staged, and the answer is None."""
    session = app.session
    try:
        plan = build(workspace(session))
        session.stage_plan(plan.changes)
    except (EditError, EditRefused, Unreadable) as exc:
        app.notify(str(exc), severity="error")
        return None
    except Exception as exc:  # noqa: BLE001 - a bug in an edit must never end the session and lose what is staged
        app.notify(f"That edit failed ({type(exc).__name__}: {exc}); nothing was changed", severity="error")
        return None
    if plan.notes:
        app.notify("\n".join(plan.notes))
    return plan


def sources_ready(app) -> bool:
    """False, with the reason shown, when sources.yml cannot be read in full: every evidence edit would be refused."""
    if app.family.tree.sources_broken:
        app.notify("sources.yml cannot be read in full; run cronicl check and fix it first", severity="error")
        return False
    return True


def location(data_dir: Path, value: str) -> str | None:
    """What `o` opens for a `media` or source file value: the web address as it is, or the file under `media/` (None
    when it is not there)."""
    if is_url(value):
        return value
    found = resolve(Path(data_dir) / "media", value)
    return str(found) if found else None


def opener() -> list[str] | None:
    if sys.platform == "darwin":
        command = "open"
    elif sys.platform.startswith("win"):
        return None
    else:
        command = "xdg-open"
    return [command] if shutil.which(command) else None


def open_externally(target: str) -> str | None:
    """Hand `target` (a file or a web address) to the system opener. None when it was started, else why not."""
    if sys.platform.startswith("win"):
        try:
            os.startfile(target)  # type: ignore[attr-defined]  # noqa: S606
        except OSError as exc:
            return f"Could not open it: {exc.strerror or exc}"
        return None
    command = opener()
    if command is None:
        return "There is no program to open files with here (xdg-open or open)"
    try:
        subprocess.Popen([*command, target], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)  # noqa: S603
    except OSError as exc:
        return f"Could not open it: {exc.strerror or exc}"
    return None


def open_value(app, value: str) -> None:
    """Open a `media` or source file value (a path under `media/` or a web address) and say why when it cannot be."""
    session = app.session
    found = location(session.data_dir, value)
    if found is None:
        if safe_relative(value) and session.pending(session.data_dir / "media" / value) is not None:
            app.notify(f"{value} is copied into media/ when you write the changes", severity="warning")
        else:
            app.notify(f"{value} is not under media/", severity="error")
        return
    problem = open_externally(found)
    if problem:
        app.notify(problem, severity="error")
