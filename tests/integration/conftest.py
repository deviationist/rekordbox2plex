"""Runs the real program, as a separate process, against synthetic libraries.

``cli`` is the only way a test starts it. The process gets a cleared environment:
no ``.env``, no variables from the machine, its own home and temp folder. Its web
traffic goes to a proxy that isn't there, or to a local stand-in. So a test can never
reach a real Plex server, a real Rekordbox library or the internet."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from factories.fake_web import FakeWeb
from factories.plex_db import LIBRARY, PlexDatabase
from factories.plex_server import FakePlexServer
from factories.rekordbox import PASSWORD, RekordboxLibrary
from rekordbox2plex import config

FAKE_DOCKER = Path(__file__).parents[1] / "factories/fake_docker.py"
TESTS = Path(__file__).parents[1]
NO_PROXY_THERE = "http://127.0.0.1:9"
MAIN = """
from factories.fake_web import redirect_requests
from rekordbox2plex.__main__ import main
redirect_requests()
main()
"""


class Cli:
    def __init__(self, root):
        self.root = root
        self.before_run = []
        for name in ("home", "tmp", "bin"):
            (root / name).mkdir()
        docker = root / "bin/docker"
        docker.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_DOCKER}" "$@"\n')
        docker.chmod(0o755)
        mappings = root / "folderMappings.json"
        mappings.write_text("{}")
        self.env = {
            "PYTHON_DOTENV_DISABLED": "1",
            # The same source the tests import, wherever that is.
            "PYTHONPATH": f"{Path(config.__file__).parents[1]}:{TESTS}",
            "http_proxy": NO_PROXY_THERE,
            "https_proxy": NO_PROXY_THERE,
            "no_proxy": "127.0.0.1",
            "HOME": str(root / "home"),
            "TMPDIR": str(root / "tmp"),
            "PATH": f"{root / 'bin'}:/usr/bin:/bin:/usr/sbin:/sbin",
            "COLUMNS": "400",
            "FAKE_DOCKER_STATE": "exited",
            "FOLDER_MAPPINGS_PATH": str(mappings),
            "RB_DATE_SNAPSHOT_PATH": str(root / "snapshots.json"),
            "RB_DATE_BACKUP_DIR": str(root / "rb-backups"),
            "TAG_BACKUP_DIR": str(root / "tag-backups"),
            "AIFF_BACKUP_DIR": str(root / "aiff-backups"),
        }

    def python(self, code, *args, stdin=""):
        for prepare in self.before_run:
            prepare()
        return subprocess.run(
            [sys.executable, "-c", code, *map(str, args)],
            env=self.env,
            cwd=self.root,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def __call__(self, *args, token=""):
        """Run the program; ``token`` is what the user types at the prompt."""
        return self.python(MAIN, *args, stdin=f"{token}\n")


@pytest.fixture
def cli(tmp_path):
    return Cli(tmp_path)


@pytest.fixture
def rekordbox(cli):
    library = RekordboxLibrary(cli.root / "rekordbox/master.db")
    cli.env["REKORDBOX_MASTERDB_PATH"] = str(library.path)
    cli.env["REKORDBOX_MASTERDB_PASSWORD"] = PASSWORD
    cli.before_run.append(library.close)
    yield library
    library.close()


@pytest.fixture
def plex_db(cli):
    database = PlexDatabase(cli.root / "plex")
    cli.env["PLEX_DB_PATH"] = str(database.path)
    cli.env["PLEX_LIBRARY_NAME"] = LIBRARY
    return database


@pytest.fixture
def plex_server(cli):
    server = FakePlexServer()
    cli.env.update(PLEX_URL=server.url, PLEX_TOKEN="t", PLEX_LIBRARY_NAME=LIBRARY)
    yield server
    server.close()
    assert server.unknown == []


@pytest.fixture
def web(cli):
    web = FakeWeb()
    cli.env["FAKE_WEB_URL"] = web.url
    yield web
    web.close()
    assert web.unknown == []


@pytest.fixture
def music(cli):
    folder = cli.root / "music"
    folder.mkdir()
    cli.env["MUSIC_ROOT"] = str(folder)
    return folder


@pytest.fixture(autouse=True)
def _planted_settings(monkeypatch):
    """Settings that would do harm if the machine's environment leaked in."""
    for name in ("PLEX_URL", "PLEX_DB_PATH", "REKORDBOX_MASTERDB_PATH"):
        monkeypatch.setitem(os.environ, name, "/leaked")
