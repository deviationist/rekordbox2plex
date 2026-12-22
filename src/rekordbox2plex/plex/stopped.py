"""The check that Plex is stopped, before a direct write to its database."""

import os
import subprocess
from typing import Optional

from ..config import get_plex_container_name, should_allow_running
from ..utils.failure import CommandFailed
from ..utils.logger import console

ABSENT = "absent"
# Any other state (running, paused, restarting...) can still have the database open.
STOPPED = ("exited", "created", "dead", ABSENT)


def _docker(*args: str) -> Optional[subprocess.CompletedProcess]:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True)
    except OSError:
        return None


def container_state(container_name: str) -> Optional[str]:
    """The container's docker state ('running', 'exited', ...), ``ABSENT`` if there
    is no such container (as after ``docker compose down``), or None if docker
    can't tell."""
    proc = _docker("container", "inspect", "-f", "{{.State.Status}}", container_name)
    if proc is None:
        return None
    if proc.returncode != 0:
        return ABSENT if "no such container" in proc.stderr.lower() else None
    return proc.stdout.strip() or None


def running_container_with(path: str) -> Optional[str]:
    """The name of a running container that can write to ``path``, if any.

    Raises ``CommandFailed`` if docker can't tell."""
    listed = _docker("ps", "-q")
    if listed is not None and listed.returncode == 0:
        ids = listed.stdout.split()
        if not ids:
            return None
        fmt = '{{.Name}}{{range .Mounts}}{{if .RW}}{{"\\t"}}{{.Source}}{{end}}{{end}}'
        proc = _docker("container", "inspect", "-f", fmt, *ids)
        if proc is not None and proc.returncode == 0:
            target = os.path.realpath(path)
            for line in proc.stdout.splitlines():
                name, *sources = line.split("\t")
                for source in sources:
                    root = os.path.realpath(source)
                    if os.path.commonpath([root, target]) == root:
                        return name.lstrip("/")
            return None
    raise CommandFailed(
        "Refusing to write: could not list the running containers, so Plex may be "
        "running. Check that Docker works, then retry."
    )


def require_plex_stopped(db_path: str) -> None:
    """Raise ``CommandFailed`` unless Plex is known to be stopped. Never stops it.

    ``--allow-running`` skips the check, for a scratch copy of the database."""
    container = get_plex_container_name()
    if should_allow_running():
        console.print(
            "[bold red]⚠ --allow-running: not checking that Plex is stopped "
            "(scratch-copy mode).[/bold red]"
        )
        return
    hint = "(or pass --allow-running, only when targeting a scratch copy)"
    state = container_state(container)
    if state is None:
        raise CommandFailed(
            f"Refusing to write: could not check that container '{container}' is "
            f"stopped. Check that Docker works, then retry.\n{hint}"
        )
    if state not in STOPPED:
        raise CommandFailed(
            f"Refusing to write: container '{container}' is {state}. Stop the Plex "
            "container first (e.g. `docker compose down` in your Plex stack "
            f"directory), then re-run.\n{hint}"
        )
    if state == ABSENT:
        # Removed, or PLEX_CONTAINER_NAME is wrong and Plex runs under another name.
        other = running_container_with(db_path)
        if other:
            raise CommandFailed(
                f"Refusing to write: there is no container '{container}', but "
                f"'{other}' is running and can write to {db_path}. If that is Plex, "
                "set PLEX_CONTAINER_NAME to it. Stop it, then re-run."
            )
