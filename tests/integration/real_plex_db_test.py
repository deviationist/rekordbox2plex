"""``dates`` and ``clear-art`` with the real Plex SQLite, on a real Plex database.

Skipped unless ``PLEX_TEST_DB`` names one. It is only read: each test works on a copy
in a temp folder, which is deleted afterwards. Needs Docker and the Plex image."""

import contextlib
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from rekordbox2plex.config import get_plex_docker_image, get_plex_sqlite_bin
from rekordbox2plex.plex.PlexDBWriter import apply_plan_docker
from rekordbox2plex.plex.poster_files import poster_file_path

SOURCE = os.environ.get("PLEX_TEST_DB")
pytestmark = pytest.mark.skipif(not SOURCE, reason="PLEX_TEST_DB is not set")

CREATED = "2020-10-10 15:45:57.775 +00:00"
EPOCH = 1602344757
ITEMS = "metadata_items"


@contextlib.contextmanager
def reading(path):
    con = sqlite3.connect(f"{Path(path).absolute().as_uri()}?mode=ro", uri=True)
    try:
        yield con
    finally:
        con.close()


class PlexCopy:
    def __init__(self, folder: Path):
        server = folder / "Plex Media Server"
        self.path = server / "Plug-in Support/Databases/com.plexapp.plugins.library.db"
        self.metadata = server / "Metadata"
        self.path.parent.mkdir(parents=True)
        self.metadata.mkdir()
        with reading(SOURCE) as source:
            copy = sqlite3.connect(self.path)
            source.backup(copy)
            copy.close()
        self.library = self.query(
            "SELECT name FROM library_sections WHERE section_type = 8 ORDER BY id"
        )[0][0]

    def query(self, sql, *params):
        with reading(self.path) as con:
            return con.execute(sql, params).fetchall()

    def run(self, sql):
        """Run SQL as the tool does: with Plex's own SQLite, in its image."""
        return apply_plan_docker(
            str(self.path), sql, get_plex_docker_image(), get_plex_sqlite_bin()
        )

    def content(self):
        """Every row of every table that plain SQLite can read, by table."""
        tables = {}
        with reading(self.path) as con:
            names = con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            for (name,) in names.fetchall():
                with contextlib.suppress(sqlite3.Error):  # Plex's own search tables
                    tables[name] = con.execute(f'SELECT * FROM "{name}"').fetchall()
            columns = [r[1] for r in con.execute(f"PRAGMA table_info({ITEMS})")]
        tables[ITEMS] = {
            (row[0], column): value
            for row in tables[ITEMS]
            for column, value in zip(columns, row)
        }
        return tables

    def changes_since(self, before):
        """The changed values in ``metadata_items``; nothing else may differ."""
        after = self.content()
        old, new = before.pop(ITEMS), after.pop(ITEMS)
        assert after.keys() == before.keys()
        assert [name for name in before if before[name] != after[name]] == []
        assert old.keys() == new.keys()
        return {key: new[key] for key in old if old[key] != new[key]}

    def is_sound(self):
        check = self.run("PRAGMA integrity_check;")
        return (check.returncode, check.stdout.strip()) == (0, "ok")


@pytest.fixture
def plex(cli, rekordbox):
    """A copy of the real database, with the real ``docker``."""
    docker = shutil.which("docker")
    assert docker, "PLEX_TEST_DB is set, but there is no docker command"
    (cli.root / "bin/docker").unlink()
    (cli.root / "bin/docker").symlink_to(docker)
    for name in ("PLEX_DOCKER_IMAGE", "PLEX_SQLITE_BIN", "DOCKER_HOST"):
        if name in os.environ:
            cli.env[name] = os.environ[name]
    cli.env["DOCKER_CONFIG"] = os.environ.get(
        "DOCKER_CONFIG", str(Path.home() / ".docker")
    )
    folder = cli.root / "plex"
    try:
        copy = PlexCopy(folder)
        cli.env["PLEX_DB_PATH"] = str(copy.path)
        cli.env["PLEX_LIBRARY_NAME"] = copy.library
        # No such container, so the check that Plex is stopped has to find out from
        # the real docker that no running container uses the copy.
        cli.env["PLEX_CONTAINER_NAME"] = "rekordbox2plex-test-no-such-container"
        yield copy
    finally:
        shutil.rmtree(folder, ignore_errors=True)  # pytest keeps its temp folders


def test_dates_changes_only_the_dates(cli, rekordbox, plex):
    tracks = plex.query(
        """
        SELECT t.id, t.parent_id, p.file
        FROM metadata_items t
        JOIN library_sections s ON s.id = t.library_section_id AND s.name = ?
        JOIN metadata_items a ON a.id = t.parent_id
        JOIN media_items m ON m.metadata_item_id = t.id
        JOIN media_parts p ON p.media_item_id = m.id
        WHERE t.metadata_type = 10 AND t.added_at != ? AND a.added_at != ?
        GROUP BY t.parent_id ORDER BY t.id LIMIT 3
        """,
        plex.library,
        EPOCH,
        EPOCH,
    )
    assert len(tracks) == 3
    for number, (_, _, file) in enumerate(tracks, 1):
        rekordbox.add_track(number, file, created_at=CREATED)
    before = plex.content()
    run = cli("dates", "--write", token="WRITE-DATES")
    assert run.returncode == 0, run.stderr
    assert plex.changes_since(before) == {
        (id, "added_at"): EPOCH for track in tracks for id in track[:2]
    }
    assert plex.is_sound()


def test_clear_art_clears_only_the_chosen_posters(cli, plex):
    items = [
        item
        for type, count in ((8, 2), (9, 1))
        for item in plex.query(
            "SELECT i.id, i.metadata_type, i.guid FROM metadata_items i "
            "JOIN library_sections s ON s.id = i.library_section_id AND s.name = ? "
            "WHERE i.metadata_type = ? ORDER BY i.id LIMIT ?",
            plex.library,
            type,
            count,
        )
    ]
    files = {}
    for id, type, guid in items:
        url = f"upload://posters/planted{id}"
        planted = plex.run(
            f"UPDATE metadata_items SET user_thumb_url = '{url}' WHERE id = {id};"
        )
        assert planted.returncode == 0, planted.stderr
        files[id] = Path(poster_file_path(str(plex.metadata), type, guid, url))
        files[id].parent.mkdir(parents=True)
        files[id].write_bytes(b"image")
    artist, kept, album = files
    before = plex.content()
    run = cli(
        *("clear-art", "--write", "--kind", "both", "--only", f"{artist},{album}"),
        token="CLEAR-IMAGES",
    )
    assert run.returncode == 0, run.stderr
    assert plex.changes_since(before) == {
        (id, "user_thumb_url"): "" for id in (artist, album)
    }
    assert [id for id in files if files[id].exists()] == [kept]
    assert plex.is_sound()


def test_a_script_that_fails_halfway_changes_nothing(plex):
    before = plex.content()
    ((id,),) = plex.query("SELECT min(id) FROM metadata_items WHERE metadata_type = 10")
    failed = plex.run(
        "BEGIN TRANSACTION;\n"
        f"UPDATE metadata_items SET added_at = 1 WHERE id = {id};\n"
        "UPDATE no_such_table SET x = 1;\n"
        "COMMIT;\n"
    )
    assert failed.returncode != 0
    assert plex.changes_since(before) == {}
