"""``aiff-titles`` on real files, found through a synthetic Plex database."""

import pytest

from factories.audio import chunks, write_aiff

TOKEN = "WRITE-TITLES"


@pytest.fixture
def library(cli, rekordbox, plex_db, music):
    """Plex knows the files as /data/...; they are in ``music``."""
    cli.env["PLEX_MEDIA_PATH_MAP"] = f"/data={music}"
    plex_db.add_album(2)
    return plex_db


@pytest.fixture
def add(library, music):
    def add(id, file, name="Old", **options):
        library.add_track(id, 2, f"/data/{file}")
        return write_aiff(music / file, name, **options)

    return add


def names(path):
    return [data.decode() for id, data in chunks(path.read_bytes()) if id == b"NAME"]


def without_name(data):
    return [c for c in chunks(data) if c[0] != b"NAME"]


def test_dry_run_shows_the_titles_and_changes_nothing(cli, add, music):
    path = add(101, "a.aiff", "Stale", id3_title="Right")
    add(102, "fine.aiff", "Same", id3_title="Same")
    add(103, "no-name.aiff", None, id3_title="Right")
    before = path.read_bytes()
    for flags in ([], ["--write", "--dry-run"]):
        run = cli("aiff-titles", *flags, token=TOKEN)
        assert "AIFF titles needing repair: 1" in run.stdout
        assert "Stale" in run.stdout and "Right" in run.stdout
    assert path.read_bytes() == before
    assert not (cli.root / "aiff-backups").exists()
    assert len(list(music.iterdir())) == 3


@pytest.mark.parametrize("aifc", [False, True], ids=["AIFF", "AIFF-C"])
@pytest.mark.parametrize("title", ["Right", "Even", "Blåbær – æøå"])
def test_write_changes_the_name_and_nothing_else(cli, add, aifc, title):
    path = add(101, "a.aiff", "Stale", id3_title=title, aifc=aifc)
    path.chmod(0o640)
    before = path.read_bytes()
    run = cli("aiff-titles", "--write", token=TOKEN)
    after = path.read_bytes()
    assert "Rewrote 1/1" in run.stdout
    assert names(path) == [title]
    assert without_name(after) == without_name(before)  # audio and ID3 included
    assert [c[0] for c in chunks(after)] == [c[0] for c in chunks(before)]
    assert int.from_bytes(after[4:8], "big") == len(after) - 8
    assert path.stat().st_mode & 0o777 == 0o640
    backup = cli.root / "aiff-backups" / path.relative_to("/")
    assert backup.read_bytes() == before


def test_remove_name_takes_the_chunk_out(cli, add):
    path = add(101, "a.aiff", "Stale", id3_title="Right")
    before = path.read_bytes()
    cli("aiff-titles", "--write", "--remove-name", token=TOKEN)
    assert chunks(path.read_bytes()) == without_name(before)


@pytest.mark.parametrize("token", ["", "write-titles", "yes"])
def test_write_needs_its_exact_token(cli, add, token):
    path = add(101, "a.aiff", "Stale", id3_title="Right")
    before = path.read_bytes()
    run = cli("aiff-titles", "--write", token=token)
    assert "Rewrote" not in run.stdout
    assert path.read_bytes() == before


def test_files_that_cannot_be_judged_are_skipped_with_a_reason(cli, add, library):
    untagged = add(101, "untagged.aiff", "Only title")
    blank = add(102, "blank.aiff", "Only title", id3_title="  ")
    library.add_track(103, 2, "/data/gone.aiff")
    library.add_track(104, 2, "/elsewhere/a.aiff")
    library.add_track(105, 2, "/data/other.flac")
    before = untagged.read_bytes(), blank.read_bytes()
    run = cli("aiff-titles", "--write", token=TOKEN)
    assert "Skipped 4 AIFF file(s)" in run.stdout
    assert run.stdout.count("no ID3 TIT2 in file") == 2
    assert "file not found on host" in run.stdout
    assert "no PLEX_MEDIA_PATH_MAP prefix" in run.stdout
    assert (untagged.read_bytes(), blank.read_bytes()) == before


def test_only_limits_the_write(cli, add):
    first = add(101, "a.aiff", "Stale", id3_title="Right")
    second = add(102, "b.aiff", "Stale", id3_title="Right")
    cli("aiff-titles", "--write", "--only", "102", token=TOKEN)
    assert (names(first), names(second)) == (["Stale"], ["Right"])


def test_one_failure_does_not_stop_the_rest(cli, add, music):
    locked = add(101, "locked/a.aiff", "Stale", id3_title="Right")
    fine = add(102, "b.aiff", "Stale", id3_title="Right")
    before = locked.read_bytes()
    locked.parent.chmod(0o555)
    try:
        run = cli("aiff-titles", "--write", token=TOKEN)
    finally:
        locked.parent.chmod(0o755)
    assert "Rewrote 1/2" in run.stdout
    assert "Failed" in run.stdout
    assert locked.read_bytes() == before
    assert names(fine) == ["Right"]
    assert [p.name for p in locked.parent.iterdir()] == ["a.aiff"]


def test_a_second_run_finds_nothing_and_keeps_the_backup(cli, add):
    path = add(101, "a.aiff", "Stale", id3_title="Right")
    before = path.read_bytes()
    cli("aiff-titles", "--write", token=TOKEN)
    run = cli("aiff-titles", "--write", "-v", token=TOKEN)
    assert "Nothing to change" in run.stdout
    backup = cli.root / "aiff-backups" / path.relative_to("/")
    assert backup.read_bytes() == before
    assert len(list(backup.parent.iterdir())) == 1


def test_refresh_asks_plex_once_per_changed_album(cli, add, plex_server):
    for id, album, title in ((101, 20, "Right"), (102, 20, "Right"), (103, 30, "Old")):
        add(id, f"{id}.aiff", id3_title=title)
        plex_server.tracks[id] = f"/data/{id}.aiff"
        plex_server.albums[id] = album
    cli("aiff-titles", "--write", "--refresh-plex", token=TOKEN)
    assert plex_server.refreshed == [20]
    assert len(plex_server.writes) == 1


def test_without_a_path_map_it_explains_what_is_missing(cli, library):
    del cli.env["PLEX_MEDIA_PATH_MAP"]
    run = cli("aiff-titles")
    assert run.returncode == 1 and "PLEX_MEDIA_PATH_MAP is not set" in run.stderr
