"""Back files up before an in-place edit, without ever losing an earlier backup."""

import filecmp
import os
import shutil
import tempfile


def backup_file(path: str, backup_dir: str) -> str:
    """Copy ``path`` under ``backup_dir``, mirroring its absolute path, and return
    the backup's path.

    An existing backup is never overwritten: it may be the only pristine copy of a
    file that a previous run already edited. If one of the backups already holds
    these exact bytes it is reused; otherwise the copy gets the next free suffix
    (``song.aiff``, ``song.aiff.1``, …), so the un-suffixed one is the oldest. The
    copy lands via a temp file, so a full disk can't leave a truncated backup."""
    base = os.path.join(backup_dir, os.path.abspath(path).lstrip("/"))
    parent = os.path.dirname(base)
    os.makedirs(parent, exist_ok=True)

    dest = base
    n = 0
    while os.path.lexists(dest):
        if os.path.isfile(dest) and filecmp.cmp(path, dest, shallow=False):
            return dest
        n += 1
        dest = f"{base}.{n}"

    fd, tmp = tempfile.mkstemp(dir=parent, suffix=".tmp")
    os.close(fd)
    try:
        shutil.copy2(path, tmp)
        os.replace(tmp, dest)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return dest
