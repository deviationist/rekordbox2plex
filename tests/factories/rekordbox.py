"""Builds an encrypted Rekordbox-style ``master.db`` from synthetic rows.

Only the tables and columns this tool touches, with Rekordbox's own names and
column types: ids are text there, which matters because the tool looks them up as
integers. Closed after each change, so by default there is no ``-wal`` file."""

import contextlib
import os
from pathlib import Path

from pysqlcipher3 import dbapi2 as sqlcipher

PASSWORD = "synthetic-test-key"
STAMP = "2026-01-01 00:00:00.000 +00:00"
START_USN = 1000

_STATUS = """
    rb_data_status INTEGER DEFAULT 0, rb_local_data_status INTEGER DEFAULT 0,
    rb_local_deleted TINYINT(1) DEFAULT 0, rb_local_synced TINYINT(1) DEFAULT 0,
    usn BIGINT DEFAULT NULL, rb_local_usn BIGINT DEFAULT NULL,
    created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL
"""
_SCHEMA = f"""
CREATE TABLE djmdContent (
    ID VARCHAR(255) PRIMARY KEY, FolderPath VARCHAR(255), Title VARCHAR(255),
    ArtistID VARCHAR(255), AlbumID VARCHAR(255), StockDate VARCHAR(255),
    DateCreated VARCHAR(255), rb_file_id VARCHAR(255), {_STATUS});
CREATE TABLE djmdArtist (ID VARCHAR(255) PRIMARY KEY, Name VARCHAR(255), {_STATUS});
CREATE TABLE djmdAlbum (
    ID VARCHAR(255) PRIMARY KEY, Name VARCHAR(255), AlbumArtistID VARCHAR(255),
    {_STATUS});
CREATE TABLE djmdPlaylist (
    ID VARCHAR(255) PRIMARY KEY, Seq INTEGER, Name VARCHAR(255), Attribute INTEGER,
    ParentID VARCHAR(255), {_STATUS});
CREATE TABLE djmdSongPlaylist (
    ID VARCHAR(255) PRIMARY KEY, PlaylistID VARCHAR(255), ContentID VARCHAR(255),
    TrackNo INTEGER, {_STATUS});
CREATE TABLE agentRegistry (
    registry_id VARCHAR(255) PRIMARY KEY, int_1 BIGINT, created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL);
"""


def schema() -> str:
    """The columns this tool uses, or the whole schema in ``REKORDBOX_TEST_SCHEMA``."""
    path = os.environ.get("REKORDBOX_TEST_SCHEMA")
    return Path(path).read_text() if path else _SCHEMA


class RekordboxLibrary:
    def __init__(self, path: Path):
        self.path = path
        self._builder = None
        path.parent.mkdir(parents=True, exist_ok=True)
        con = self._build()
        con.execute("PRAGMA journal_mode = WAL")
        con.executescript(schema())
        con.execute(
            "INSERT INTO agentRegistry (registry_id, int_1, created_at, "
            "updated_at) VALUES ('localUpdateCount', ?, ?, ?)",
            (START_USN, STAMP, STAMP),
        )

    @contextlib.contextmanager
    def connect(self):
        """A connection of its own, closed (and so checkpointed) at the end."""
        self.close()
        con = self._open()
        try:
            yield con
            con.commit()
        finally:
            con.close()

    def _open(self):
        con = sqlcipher.connect(str(self.path))
        con.execute(f"PRAGMA key = '{PASSWORD}'")
        return con

    def _build(self):
        """The connection rows are added through. Kept open between calls, since
        deriving the key is slow; ``Cli`` closes it before the program starts."""
        if self._builder is None:
            self._builder = self._open()
        return self._builder

    def close(self):
        if self._builder is not None:
            self._builder.commit()
            self._builder.close()
            self._builder = None

    def query(self, sql, *params):
        return self._build().execute(sql, params).fetchall()

    def add_track(self, id, path, title="Track", created_at=STAMP, **columns):
        """``columns``: any other djmdContent column, by name."""
        row = {
            "ID": str(id),
            "FolderPath": str(path),
            "Title": title,
            "rb_file_id": f"file-{id}",
            "created_at": created_at,
            "updated_at": STAMP,
            **columns,
        }
        self._insert("djmdContent", row)

    def add_artist(self, id, name):
        stamps = {"created_at": STAMP, "updated_at": STAMP}
        self._insert("djmdArtist", {"ID": str(id), "Name": name, **stamps})

    def add_album(self, id, name, artist=None):
        stamps = {"created_at": STAMP, "updated_at": STAMP}
        row = {"ID": str(id), "Name": name, "AlbumArtistID": artist, **stamps}
        self._insert("djmdAlbum", row)

    def _insert(self, table, row):
        marks = ", ".join("?" * len(row))
        sql = f"INSERT INTO {table} ({', '.join(row)}) VALUES ({marks})"
        self._build().execute(sql, tuple(row.values()))

    def add_folder(self, id, name, parent="root"):
        self.add_playlist(id, name, [], parent, attribute=1)

    def add_playlist(self, id, name, tracks, parent="root", attribute=0):
        """``tracks``: Rekordbox track ids in playlist order."""
        con = self._build()
        con.execute(
            "INSERT INTO djmdPlaylist (ID, Seq, Name, Attribute, ParentID, "
            "created_at, updated_at) VALUES (?, 1, ?, ?, ?, ?, ?)",
            (str(id), name, attribute, str(parent), STAMP, STAMP),
        )
        for no, track in enumerate(tracks, 1):
            self.add_entry(con, id, track, no)

    @staticmethod
    def add_entry(con, playlist, track, no, deleted=0):
        con.execute(
            "INSERT INTO djmdSongPlaylist (ID, PlaylistID, ContentID, TrackNo, "
            "rb_local_deleted, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (f"{playlist}-{no}", str(playlist), str(track), no, deleted, STAMP, STAMP),
        )
