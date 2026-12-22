"""The Rekordbox database layer against a disposable, encrypted ``master.db``.

Runs in this process, on real SQLCipher files built by ``factories/rekordbox.py``."""

import pytest

from factories.rekordbox import PASSWORD, STAMP, START_USN
from rekordbox2plex.rekordbox import RekordboxDB as module
from rekordbox2plex.rekordbox.RekordboxDB import RekordboxDB
from rekordbox2plex.rekordbox.RekordboxDBWriter import RekordboxDBWriter
from rekordbox2plex.rekordbox.resolvers.added_at import (
    read_rb_added_at_raw,
    resolve_rb_added_at,
)
from rekordbox2plex.rekordbox.resolvers.metadata import (
    get_all_rb_track_ids,
    get_rb_metadata,
)
from rekordbox2plex.rekordbox.resolvers.playlist import (
    get_all_playlists,
    get_ignored_playlist_names,
    get_playlist_tracks,
)
from rekordbox2plex.rekordbox.resolvers.track import resolve_track_id_by_rb_path

CREATED = "2020-10-10 15:45:57.775 +00:00"


@pytest.fixture
def db(rekordbox, tmp_path, monkeypatch):
    """The disposable library, as the one this process is configured to read."""
    monkeypatch.setenv("REKORDBOX_MASTERDB_PATH", str(rekordbox.path))
    monkeypatch.setenv("REKORDBOX_MASTERDB_PASSWORD", PASSWORD)
    monkeypatch.setenv("REKORDBOX_COPY_DB_BEFORE_SYNC", "true")
    monkeypatch.delenv("REKORDBOX_ADDED_AT_FIELD", raising=False)
    temp = tmp_path / "copies"
    temp.mkdir()
    monkeypatch.setattr(module.tempfile, "tempdir", str(temp))
    RekordboxDB().close()
    yield rekordbox
    RekordboxDB().close()


def read(db):
    db.close()  # finish building before the first read
    return RekordboxDB().cursor


def folder(db):
    return {p.name: p.read_bytes() for p in db.path.parent.glob("master.db*")}


# --- opening --------------------------------------------------------------------


def test_the_file_is_encrypted(db):
    db.close()
    assert not db.path.read_bytes().startswith(b"SQLite format 3")


def test_reading_leaves_the_original_and_no_copy(db, tmp_path):
    db.add_track(1, "/a.mp3")
    db.close()
    before = folder(db)
    assert resolve_track_id_by_rb_path("/a.mp3") == 1
    (copy,) = (tmp_path / "copies").iterdir()
    assert copy.stat().st_mode & 0o077 == 0  # private to this user
    RekordboxDB().close()
    assert folder(db) == before
    assert list((tmp_path / "copies").iterdir()) == []


def test_the_reading_connection_cannot_write(db):
    cursor = read(db)
    with pytest.raises(Exception, match="readonly"):
        cursor.execute("DELETE FROM djmdContent")


def test_uncheckpointed_changes_are_read_without_touching_the_original(db):
    with db.connect() as rekordbox_running:
        rekordbox_running.execute("SELECT count(*) FROM djmdContent").fetchone()
        db.add_track(1, "/new.mp3")
        db.close()
        files = {k: v for k, v in folder(db).items() if not k.endswith("-shm")}
        assert files["master.db-wal"]
        assert resolve_track_id_by_rb_path("/new.mp3") == 1
        after = {k: v for k, v in folder(db).items() if not k.endswith("-shm")}
        assert after == files


def test_a_copy_taken_during_a_change_is_retried(db, monkeypatch):
    db.close()
    copyfile, copies = module.shutil.copyfile, []

    def copy_while_changing(src, dst):
        copyfile(src, dst)
        copies.append(src)
        if len(copies) == 1:
            db.add_track(1, "/late.mp3")
            db.close()

    monkeypatch.setattr(module.shutil, "copyfile", copy_while_changing)
    monkeypatch.setattr(module, "COPY_RETRY_SECONDS", 0)
    assert resolve_track_id_by_rb_path("/late.mp3") == 1
    assert len(copies) == 2


def test_a_database_that_never_settles_is_refused(db, monkeypatch):
    db.close()
    changes = iter(range(100))
    monkeypatch.setattr(module, "stat_signature", lambda _: next(changes))
    monkeypatch.setattr(module, "COPY_RETRY_SECONDS", 0)
    with pytest.raises(RuntimeError, match="keeps changing"):
        RekordboxDB().cursor


def test_a_wrong_password_stops_the_program(cli, rekordbox):
    cli.env["REKORDBOX_MASTERDB_PASSWORD"] = "wrong"
    run = cli("playlists")
    assert run.returncode == 1
    assert "check DB path and password" in run.stderr
    assert "Traceback" not in run.stderr
    assert list((cli.root / "tmp").iterdir()) == []


# --- tracks ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "columns",
    [{"rb_local_deleted": 1}, {"rb_data_status": 1}, {"rb_file_id": 0}],
    ids=["deleted", "not live", "no file"],
)
def test_only_live_tracks_are_found(db, columns):
    db.add_track(1, "/live.mp3")
    db.add_track(2, "/gone.mp3", **columns)
    db.close()
    assert resolve_track_id_by_rb_path("/live.mp3") == 1
    assert resolve_track_id_by_rb_path("/gone.mp3") is None
    assert get_all_rb_track_ids() == {1}


def test_ignored_folders_are_left_out(db):
    db.add_track(1, "/music/a.mp3")
    db.add_track(2, "/music/Memes/b.mp3")
    db.close()
    assert get_all_rb_track_ids(["Memes"]) == {1}


def test_metadata_comes_from_the_linked_rows(db):
    db.add_artist(1, "Track Artist")
    db.add_artist(2, "Album Artist")
    db.add_album(1, "Album", artist="2")
    db.add_track(1, "/a.mp3", "Title", ArtistID="1", AlbumID="1")
    db.add_track(2, "/b.mp3", "Bare")
    db.close()
    assert get_rb_metadata(1) == {
        "title": "Title",
        "artist": "Track Artist",
        "album": "Album",
        "album_artist": "Album Artist",
        "folder_path": "/a.mp3",
    }
    bare = get_rb_metadata(2)
    assert bare["title"] == "Bare" and bare["artist"] is bare["album"] is None
    assert get_rb_metadata(3) is None


def test_dates_are_read_raw_and_as_epoch(db):
    db.add_track(1, "/a.mp3", created_at=CREATED, StockDate="2020-10-10")
    db.close()
    assert read_rb_added_at_raw(1) == CREATED
    assert read_rb_added_at_raw(1, "StockDate") == "2020-10-10"
    assert read_rb_added_at_raw(1, "DateCreated") is None
    assert resolve_rb_added_at(1) == 1602344757
    assert resolve_rb_added_at(2) is None


# --- playlists ------------------------------------------------------------------


def test_playlists_are_flattened_sorted_and_filtered(db):
    for id in (1, 2):
        db.add_track(id, f"/{id}.mp3")
    db.add_folder(10, "Sets")
    db.add_playlist(11, "b", [1], parent=10)
    db.add_playlist(12, "A", [2])
    db.add_playlist(13, "Empty", [])
    db.add_playlist(14, "Private", [1])
    db.close()
    names = [p.name for p in get_all_playlists(["Private"])]
    assert names == ["A", "Sets/b"]
    assert get_ignored_playlist_names(["Private"]) == {"Private"}


def test_playlist_tracks_are_live_and_in_order(db):
    for id in (1, 2, 3):
        db.add_track(id, f"/{id}.mp3")
    db.add_track(4, "/deleted.mp3", rb_local_deleted=1)
    db.add_playlist(10, "Mix", [])
    with db.connect() as con:
        for track, no in ((3, 10), (1, 9), (4, 2), (1, 1)):  # 10 after 9, as numbers
            db.add_entry(con, 10, track, no)
        db.add_entry(con, 10, 2, 3, deleted=1)
    assert [int(t.id) for t in get_playlist_tracks(10)] == [1, 1, 3]


# --- the writer -----------------------------------------------------------------


@pytest.fixture
def writer(db):
    for id in (1, 2):
        db.add_track(id, f"/{id}.mp3")
    db.close()
    with RekordboxDBWriter(str(db.path), PASSWORD) as writer:
        yield writer


SELECT = "SELECT created_at, rb_local_usn FROM djmdContent ORDER BY ID"


def test_a_write_updates_the_rows_and_the_counter(db, writer):
    result = writer.apply_date_updates([(1, CREATED), (2, STAMP)], "created_at")
    assert result == {
        "applied": 1,
        "skipped": 1,
        "final_usn": START_USN + 1,
        "checkpointed": True,
    }
    assert db.query(SELECT) == [(CREATED, START_USN + 1), (STAMP, None)]
    assert writer.read_local_update_count() == START_USN + 1


def test_a_write_that_fails_halfway_changes_nothing(db, writer):
    with db.connect() as con:
        con.execute(
            "CREATE TRIGGER fail BEFORE UPDATE ON djmdContent WHEN old.ID = '2' "
            "BEGIN SELECT RAISE(FAIL, 'planted'); END"
        )
    with pytest.raises(Exception, match="planted"):
        writer.apply_date_updates([(1, CREATED), (2, CREATED)], "created_at")
    assert db.query(SELECT) == [(STAMP, None), (STAMP, None)]
    assert writer.read_local_update_count() == START_USN


def test_the_written_file_passes_an_integrity_check(db, writer):
    writer.apply_date_updates([(1, CREATED)], "created_at")
    assert db.query("PRAGMA integrity_check") == [("ok",)]
