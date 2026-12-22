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
