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


def test_a_snapshot_dry_run_saves_nothing(cli, rekordbox, music):
    write_aiff(music / "a.aiff")
    rekordbox.add_track(1, write_mp3(music / "a.mp3"), created_at=OLD)
    assert OLD in cli("rb-dates", "snapshot", "--dry-run").stdout
    assert not (cli.root / "snapshots.json").exists()


def test_a_later_snapshot_does_not_lose_the_first_date(cli, swapped):
    cli("rb-dates", "snapshot")
    assert [s["value"] for s in snapshots(cli).values()] == [OLD]


def test_a_file_not_added_again_yet_waits_in_the_snapshot(cli, swapped, music):
    write_aiff(music / "b.aiff")
    swapped.add_track(3, write_mp3(music / "b.mp3"), created_at=OLD)
    cli("rb-dates", "snapshot")
    cli(*APPLY, "--write", token="WRITE-RB-DATES")
    assert list(snapshots(cli)) == [str(music / "b.aiff")]
    assert dict(r[:2] for r in state(swapped)[0]) == {"1": OLD, "2": OLD, "3": OLD}


def test_applied_entries_can_be_kept_and_applying_again_is_harmless(cli, swapped):
    cli(*APPLY, "--write", "--keep-applied", token="WRITE-RB-DATES")
    after = state(swapped)
    assert len(snapshots(cli)) == 1
    cli(*APPLY, "--write", "--keep-applied", token="WRITE-RB-DATES")
    assert state(swapped) == after


def test_paths_go_from_host_to_container_to_rekordbox(cli, rekordbox, music):
    cli.env["PLEX_MEDIA_PATH_MAP"] = f"/data={music}"
    mappings = cli.root / "folderMappings.json"
    mappings.write_text('{"/data": "/Volumes/USB"}')
    write_mp3(music / "a.mp3"), write_aiff(music / "a.aiff")
    rekordbox.add_track(1, "/Volumes/USB/a.mp3", created_at=OLD)
    cli("rb-dates", "snapshot")
    rekordbox.add_track(2, "/Volumes/USB/a.aiff", created_at=NEW)
    cli(*APPLY, "--write", token="WRITE-RB-DATES")
    assert state(rekordbox)[0][1][:2] == ("2", OLD)


def test_a_date_from_another_field_is_not_restored(cli, swapped):
    cli.env["REKORDBOX_ADDED_AT_FIELD"] = "StockDate"
    run = cli(*APPLY, "--write", token="WRITE-RB-DATES")
    assert "captured from created_at" in run.stdout
    assert state(swapped) == UNCHANGED
    assert swapped.query("SELECT StockDate FROM djmdContent") == [(None,), (None,)]
    assert len(snapshots(cli)) == 1


def test_dates_that_did_not_reach_master_db_are_reported(cli, swapped):
    """A reader that started before the write keeps SQLite from emptying the WAL."""
    with swapped.connect() as con:
        con.execute("BEGIN")
        con.execute("SELECT count(*) FROM djmdContent").fetchone()
        run = cli(*APPLY, "--write", "--allow-running", token="WRITE-RB-DATES")
    assert run.returncode == 1
    assert "only in master.db-wal" in run.stderr
    assert len(snapshots(cli)) == 1


def test_a_refused_write_exits_with_an_error(cli, swapped):
    assert cli(*APPLY, "--write", token="no").returncode == 1
    with swapped.connect() as con:
        con.execute("SELECT count(*) FROM djmdContent").fetchone()
        run = cli(*APPLY, "--write", "--ignore-wal", token="WRITE-RB-DATES")
    assert run.returncode == 1 and "Refusing to write" in run.stderr
