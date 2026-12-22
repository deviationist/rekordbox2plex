"""``rb-dates``: the one write to the Rekordbox database."""

import json

import pytest

from factories.audio import write_aiff, write_mp3
from factories.rekordbox import PASSWORD, START_USN
from rekordbox2plex.rekordbox.RekordboxDBWriter import RekordboxDBWriter

OLD = "2019-03-04 05:06:07.890 +00:00"
NEW = "2026-12-01 10:00:00.000 +00:00"
APPLY = ("rb-dates", "apply", "--stability-wait", "0.05")


@pytest.fixture
def swapped(cli, rekordbox, music):
    """A snapshot taken before the MP3 (row 1) was replaced by the AIFF (row 2)."""
    mp3, aiff = write_mp3(music / "a.mp3"), write_aiff(music / "a.aiff")
    rekordbox.add_track(1, mp3, created_at=OLD)
    run = cli("rb-dates", "snapshot")
    assert run.returncode == 0, run.stderr
    rekordbox.add_track(2, aiff, created_at=NEW)
    rekordbox.close()
    return rekordbox


def state(library):
    rows = library.query("SELECT ID, created_at, rb_local_usn FROM djmdContent")
    usn = library.query("SELECT int_1 FROM agentRegistry")
    return sorted(rows), usn[0][0]


UNCHANGED = ([("1", OLD, None), ("2", NEW, None)], START_USN)


def snapshots(cli):
    return json.loads((cli.root / "snapshots.json").read_text())


def test_apply_restores_the_date(cli, swapped):
    before = swapped.path.read_bytes()
    run = cli(*APPLY, "--write", token="WRITE-RB-DATES")
    assert run.returncode == 0, run.stderr
    # Checked on the file alone, as a sync tool carries it: nothing left in a WAL.
    assert not swapped.path.with_name("master.db-wal").exists()
    usn = START_USN + 1
    assert state(swapped) == ([("1", OLD, None), ("2", OLD, usn)], usn)
    (backup,) = (cli.root / "rb-backups").glob("*/master.db")
    assert backup.read_bytes() == before
    assert snapshots(cli) == {}


@pytest.mark.parametrize(
    "args, token",
    [((), "WRITE-RB-DATES"), (("--write",), ""), (("--write",), "write-rb-dates")],
)
def test_apply_needs_write_and_its_exact_token(cli, swapped, args, token):
    cli(*APPLY, *args, token=token)
    assert state(swapped) == UNCHANGED
    assert len(snapshots(cli)) == 1


def test_apply_refuses_while_the_library_is_open(cli, swapped):
    with swapped.connect() as con:
        con.execute("SELECT count(*) FROM djmdContent").fetchone()
        run = cli(*APPLY, "--write", "--ignore-wal", token="WRITE-RB-DATES")
    assert "has" in run.stderr + run.stdout and "open" in run.stderr + run.stdout
    assert state(swapped) == UNCHANGED
    assert not (cli.root / "rb-backups").exists()


@pytest.mark.parametrize(
    "command",
    [("rb-dates", "snapshot"), APPLY, ("lossless-tags", "--write", "--snapshot-dates")],
    ids=["snapshot", "apply", "lossless-tags"],
)
def test_an_unreadable_snapshot_file_is_left_alone(cli, swapped, music, command):
    file = cli.root / "snapshots.json"
    file.write_text('{"/gone.aiff": {"value": "2001')
    tagged = (music / "a.aiff").read_bytes()
    run = cli(*command, token="WRITE-TAGS")
    assert run.returncode == 1
    assert "Cannot read the date snapshot file" in run.stderr
    assert file.read_text() == '{"/gone.aiff": {"value": "2001'
    assert (music / "a.aiff").read_bytes() == tagged


def test_the_write_reaches_master_db_with_another_connection_open(rekordbox):
    """Only the explicit checkpoint does that: SQLite's own runs when the last
    connection closes."""
    rekordbox.add_track(1, "/a.aiff", created_at=NEW)
    with rekordbox.connect() as con:
        con.execute("SELECT count(*) FROM djmdContent").fetchone()
        with RekordboxDBWriter(str(rekordbox.path), PASSWORD) as writer:
            writer.apply_date_updates([(1, OLD)], "created_at")
        assert rekordbox.path.with_name("master.db-wal").stat().st_size == 0
    assert state(rekordbox)[0] == [("1", OLD, START_USN + 1)]
