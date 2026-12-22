"""Builds the part of Plex's library database that this tool reads and writes."""

import contextlib
import hashlib
import sqlite3
from pathlib import Path

LIBRARY = "Test Music"

_SCHEMA = """
CREATE TABLE library_sections (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE metadata_items (
    id INTEGER PRIMARY KEY, library_section_id INTEGER, metadata_type INTEGER,
    parent_id INTEGER, guid TEXT, title TEXT, original_title TEXT,
    user_thumb_url TEXT DEFAULT '', added_at INTEGER);
CREATE TABLE media_items (id INTEGER PRIMARY KEY, metadata_item_id INTEGER);
CREATE TABLE media_parts (id INTEGER PRIMARY KEY, media_item_id INTEGER, file TEXT);
"""


class PlexDatabase:
    """Laid out as on a real server, so the Metadata folder is found from it."""

    def __init__(self, root: Path):
        server = root / "Plex Media Server"
        self.path = server / "Plug-in Support/Databases/com.plexapp.plugins.library.db"
        self.metadata = server / "Metadata"
        self.path.parent.mkdir(parents=True)
        self.metadata.mkdir()
        with self.connect() as con:
            con.executescript(_SCHEMA)
            con.execute("INSERT INTO library_sections VALUES (1, ?)", (LIBRARY,))

    @contextlib.contextmanager
    def connect(self):
        con = sqlite3.connect(self.path)
        try:
            yield con
            con.commit()
        finally:
            con.close()

    def query(self, sql, *params):
        with self.connect() as con:
            return con.execute(sql, params).fetchall()

    def _item(
        self, con, id, type, title, parent=None, added_at=0, thumb="", artist=None
    ):
        con.execute(
            "INSERT INTO metadata_items VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?)",
            (id, type, parent, f"local://{id}", title, artist, thumb, added_at),
        )

    def add_artist(self, id, name):
        with self.connect() as con:
            self._item(con, id, 8, name)

    def add_album(self, id, title="Album", added_at=0, artist=None):
        """``artist``: the album artist's id."""
        with self.connect() as con:
            self._item(con, id, 9, title, parent=artist, added_at=added_at)

    def add_track(self, id, album, file, title="Track", added_at=0, artist=None):
        """``artist``: the track's own artist name, where it isn't the album's."""
        with self.connect() as con:
            self._item(con, id, 10, title, album, added_at, artist=artist)
            con.execute("INSERT INTO media_items VALUES (?, ?)", (id, id))
            con.execute("INSERT INTO media_parts VALUES (?, ?, ?)", (id, id, str(file)))

    def add_artist_with_poster(self, id, name="Artist") -> Path:
        """An artist with an uploaded poster; returns the image file's path."""
        with self.connect() as con:
            self._item(con, id, 8, name, thumb=f"upload://posters/poster{id}")
        digest = hashlib.sha1(f"local://{id}".encode()).hexdigest()
        bundle = self.metadata / "Artists" / digest[0] / f"{digest[1:]}.bundle"
        image = bundle / "Uploads/posters" / f"poster{id}"
        image.parent.mkdir(parents=True)
        image.write_bytes(b"image")
        return image

    def fail_updates_of(self, id):
        """Make updates of one row fail, without a rollback of its own."""
        with self.connect() as con:
            con.execute(
                f"CREATE TRIGGER fail BEFORE UPDATE ON metadata_items "
                f"WHEN old.id = {int(id)} BEGIN SELECT RAISE(FAIL, 'planted'); END"
            )

    def added_at(self):
        return dict(self.query("SELECT id, added_at FROM metadata_items ORDER BY id"))
