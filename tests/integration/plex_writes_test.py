"""``dates`` and ``clear-art``: direct writes to Plex's database."""

import pytest

CREATED = "2020-10-10 15:45:57.775 +00:00"
EPOCH = 1602344757


@pytest.fixture
def dated(rekordbox, plex_db):
    """Tracks 11 and 12 on album 10; Rekordbox has older dates for both."""
    plex_db.add_album(10, added_at=9)
    for id in (11, 12):
        rekordbox.add_track(id, f"/music/{id}.mp3", created_at=CREATED)
        plex_db.add_track(id, 10, f"/music/{id}.mp3", added_at=9)
    return plex_db


BEFORE = {10: 9, 11: 9, 12: 9}
AFTER = {10: EPOCH, 11: EPOCH, 12: EPOCH}


def test_dates_are_written(cli, dated):
    run = cli("dates", "--write", token="WRITE-DATES")
    assert dated.added_at() == AFTER, run.stdout + run.stderr


@pytest.mark.parametrize("args", [(), ("--dry-run",), ("--write", "--dry-run")])
def test_dates_reads_only_by_default(cli, dated, args):
    cli("dates", *args, token="WRITE-DATES")
    assert dated.added_at() == BEFORE


@pytest.mark.parametrize("token", ["", "write-dates", "yes"])
def test_dates_needs_its_exact_token(cli, dated, token):
    cli("dates", "--write", token=token)
    assert dated.added_at() == BEFORE


@pytest.mark.parametrize(
    "args, changed",
    [
        (["--only", "11"], {11}),
        (["--only", "10"], {10}),
        (["--no-tracks"], {10}),
        (["--no-albums"], {11, 12}),
    ],
)
def test_dates_can_be_limited(cli, dated, args, changed):
    cli("dates", "--write", *args, token="WRITE-DATES")
    assert dated.added_at() == {
        id: EPOCH if id in changed else 9 for id in (10, 11, 12)
    }


def test_an_album_gets_its_oldest_tracks_date(cli, rekordbox, dated):
    rekordbox.add_track(
        13, "/music/13.mp3", created_at="2026-01-01 00:00:00.000 +00:00"
    )
    dated.add_track(13, 10, "/music/13.mp3", added_at=9)
    dated.add_track(14, 10, "/music/unknown.mp3", added_at=9)
    cli("dates", "--write", token="WRITE-DATES")
    assert dated.added_at() == {**AFTER, 13: 1767225600, 14: 9}


def test_the_plan_file_holds_the_updates_and_applies_nothing(cli, dated):
    plan = cli.root / "plan.sql"
    cli("dates", "--plan-file", plan)
    assert plan.read_text().count("UPDATE metadata_items") == 3
    assert dated.added_at() == BEFORE


def test_one_item_can_be_checked_without_writing(cli, dated):
    for flag, id in (("--validate-track", 11), ("--validate-album", 10)):
        run = cli("dates", flag, id, "--write", token="WRITE-DATES")
        assert run.returncode == 0, run.stderr
        assert str(EPOCH) in run.stdout
    assert dated.added_at() == BEFORE


def test_dates_through_plain_sqlite(cli, dated):
    cli.env["PLEX_SQLITE_MECHANISM"] = "sqlite3"
    cli("dates", "--write", token="WRITE-DATES")
    assert dated.added_at() == AFTER


def test_dates_refuses_while_plex_runs(cli, dated):
    cli.env["FAKE_DOCKER_STATE"] = "running"
    run = cli("dates", "--write", token="WRITE-DATES")
    assert dated.added_at() == BEFORE
    assert "Refusing to write" in run.stdout + run.stderr


def test_a_failed_dates_write_changes_nothing(cli, dated):
    dated.fail_updates_of(12)
    run = cli("dates", "--write", token="WRITE-DATES")
    assert "write failed" in run.stdout + run.stderr
    assert dated.added_at() == BEFORE


WRITES = [("dates", "WRITE-DATES"), ("clear-art", "CLEAR-IMAGES")]


@pytest.fixture
def database(dated):
    dated.poster = dated.add_artist_with_poster(21)
    return dated


def changed(db):
    return db.added_at()[11] != 9 or selected(db) == [] or not db.poster.exists()


@pytest.mark.parametrize("command, token", WRITES)
@pytest.mark.parametrize("state", ["running", "paused", "restarting", "broken"])
def test_a_write_needs_plex_known_to_be_stopped(cli, database, command, token, state):
    cli.env["FAKE_DOCKER_STATE"] = state
    run = cli(command, "--write", token=token)
    assert not changed(database)
    assert run.returncode == 1 and "Refusing to write" in run.stderr


@pytest.mark.parametrize("command, token", WRITES)
@pytest.mark.parametrize("mounted, allowed", [("plex", False), ("music", True)])
def test_a_removed_container_counts_as_stopped_unless_another_uses_the_database(
    cli, database, command, token, mounted, allowed
):
    """`docker compose down` removes it; so may a wrong PLEX_CONTAINER_NAME seem to."""
    cli.env["FAKE_DOCKER_STATE"] = "absent"
    cli.env["FAKE_DOCKER_OTHER_MOUNT"] = str(cli.root / mounted)
    run = cli(command, "--write", token=token)
    assert changed(database) == allowed, run.stdout + run.stderr
    assert run.returncode == (0 if allowed else 1)


@pytest.mark.parametrize("command, token", WRITES)
@pytest.mark.parametrize("only", [",", "", " ", "x"])
def test_only_without_an_id_never_means_everything(cli, database, command, token, only):
    run = cli(command, "--write", "--only", only, token=token)
    assert not changed(database)
    assert run.returncode == 1 and "--only needs" in run.stderr


@pytest.mark.parametrize("args", [(), ("--allow-running",)])
@pytest.mark.parametrize("beside_live", [True, False])
def test_clear_art_on_a_copy_keeps_the_live_files(cli, database, args, beside_live):
    live = database.path
    copy = live.with_name("copy.db") if beside_live else cli.root / "a/b/c/copy.db"
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(live.read_bytes())
    cli.env["PLEX_DB_PATH"] = str(copy)
    cli.env["PLEX_METADATA_PATH"] = str(live.parents[2] / "Metadata")
    run = cli("clear-art", "--write", *args, token="CLEAR-IMAGES")
    assert run.returncode == 0, run.stderr
    assert "Cleared 1 poster" in run.stdout and "Keeping all image files" in run.stdout
    assert database.poster.exists() and selected(database) == [21]


@pytest.mark.parametrize("command, token", WRITES)
def test_a_write_that_did_not_happen_exits_with_an_error(cli, database, command, token):
    assert cli(command, "--write", token="no").returncode == 1
    database.fail_updates_of(11 if command == "dates" else 21)
    assert cli(command, "--write", token=token).returncode == 1
    del cli.env["PLEX_DB_PATH"]
    assert cli(command).returncode == 1


@pytest.fixture
def posters(rekordbox, plex_db):
    return plex_db, [plex_db.add_artist_with_poster(id) for id in (21, 22)]


def selected(db):
    sql = "SELECT id FROM metadata_items WHERE user_thumb_url != '' ORDER BY id"
    return [id for (id,) in db.query(sql)]


def test_clear_art_clears_the_selection_and_the_file(cli, posters):
    db, (first, second) = posters
    run = cli("clear-art", "--write", "--only", 21, token="CLEAR-IMAGES")
    assert selected(db) == [22], run.stdout + run.stderr
    assert not first.exists() and second.exists()


@pytest.mark.parametrize(
    "args, token, state",
    [
        ((), "CLEAR-IMAGES", "exited"),
        (("--write",), "clear-images", "exited"),
        (("--write",), "CLEAR-IMAGES", "running"),
    ],
    ids=["dry run", "wrong token", "Plex running"],
)
def test_clear_art_leaves_everything(cli, posters, args, token, state):
    db, images = posters
    cli.env["FAKE_DOCKER_STATE"] = state
    cli("clear-art", *args, token=token)
    assert selected(db) == [21, 22]
    assert all(image.exists() for image in images)


def test_a_failed_clear_art_write_changes_nothing(cli, posters):
    db, images = posters
    db.fail_updates_of(22)
    cli("clear-art", "--write", token="CLEAR-IMAGES")
    assert selected(db) == [21, 22]
    assert all(image.exists() for image in images)
