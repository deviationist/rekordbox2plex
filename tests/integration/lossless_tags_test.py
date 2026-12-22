"""``lossless-tags``: the MP3 may only go once the AIFF is known to be good."""

import json

import pytest
from mutagen.aiff import AIFF

from factories.audio import aiff_bytes, write_aiff, write_mp3
from rekordbox2plex.utils.aiff_chunks import audio_digest, read_name

DELETE = ("lossless-tags", "--write", "--delete-lossy")


@pytest.fixture
def pair(rekordbox, music):
    return (
        write_mp3(music / "a.mp3", title="Real Title", year="2019"),
        write_aiff(music / "a.aiff", name="Stale"),
    )


def test_tags_move_and_the_mp3_goes(cli, pair):
    mp3, aiff = pair
    original, audio = aiff.read_bytes(), audio_digest(str(aiff))
    run = cli(*DELETE, token="WRITE-TAGS")
    assert not mp3.exists(), run.stdout + run.stderr
    tags = AIFF(aiff).tags
    assert str(tags["TIT2"]) == read_name(str(aiff)) == "Real Title"
    assert audio_digest(str(aiff)) == audio
    backup = cli.root / "tag-backups" / str(aiff).lstrip("/")
    assert backup.read_bytes() == original
    assert [p.name for p in aiff.parent.iterdir()] == ["a.aiff"]  # no temp files


@pytest.mark.parametrize(
    "args, token",
    [
        (("lossless-tags", "--delete-lossy"), "WRITE-TAGS"),
        (DELETE, "write-tags"),
        ((*DELETE, "--dry-run"), "WRITE-TAGS"),
    ],
    ids=["no --write", "wrong token", "dry run"],
)
def test_nothing_changes_without_write_and_token(cli, pair, args, token):
    mp3, aiff = pair
    original = aiff.read_bytes()
    cli(*args, token=token)
    assert mp3.exists() and aiff.read_bytes() == original


def test_a_second_run_keeps_the_pristine_backup(cli, pair):
    mp3, aiff = pair
    original = aiff.read_bytes()
    cli("lossless-tags", "--write", token="WRITE-TAGS")
    write_mp3(mp3, title="Edited later")
    cli("lossless-tags", "--write", token="WRITE-TAGS")
    assert str(AIFF(aiff).tags["TIT2"]) == "Edited later"
    backup = cli.root / "tag-backups" / str(aiff).lstrip("/")
    assert backup.read_bytes() == original


def test_a_truncated_aiff_is_skipped(cli, pair):
    mp3, aiff = pair
    partial = aiff.read_bytes()[:500]
    aiff.write_bytes(partial)
    run = cli(*DELETE, token="WRITE-TAGS")
    assert mp3.exists() and aiff.read_bytes() == partial
    assert "truncated" in run.stdout


def test_an_mp3_without_a_title_is_skipped(cli, pair):
    mp3, aiff = pair
    original = aiff.read_bytes()
    write_mp3(mp3, title=None)
    run = cli(*DELETE, token="WRITE-TAGS")
    assert mp3.exists() and aiff.read_bytes() == original
    assert "no title" in run.stdout


def test_two_lossy_files_for_one_aiff_are_skipped(cli, pair, music):
    mp3, aiff = pair
    original = aiff.read_bytes()
    other = write_mp3(music / "a.mp2", title="Other")
    cli(*DELETE, "--lossy-exts", ".mp3,.mp2", token="WRITE-TAGS")
    assert mp3.exists() and other.exists() and aiff.read_bytes() == original


def test_two_names_for_one_aiff_are_skipped(cli, pair, music):
    mp3, aiff = pair
    original = aiff.read_bytes()
    other = write_mp3(music / "b.mp3", title="Other")
    (music / "b.aiff").symlink_to(aiff)
    cli(*DELETE, token="WRITE-TAGS")
    assert mp3.exists() and other.exists() and aiff.read_bytes() == original


def test_an_mp3_whose_date_was_not_captured_is_kept(cli, pair, music, rekordbox):
    mp3, _ = pair
    unknown = write_mp3(music / "b.mp3")
    tagged = write_aiff(music / "b.aiff")
    rekordbox.add_track(1, mp3)
    run = cli(*DELETE, "--snapshot-dates", token="WRITE-TAGS")
    assert not mp3.exists() and unknown.exists(), run.stdout + run.stderr
    assert str(unknown) in run.stdout
    assert AIFF(tagged).tags is not None  # its tags are still copied
    saved = json.loads((cli.root / "snapshots.json").read_text())
    assert list(saved) == [str(music / "a.aiff")]


def test_a_failure_leaves_the_original_and_the_mp3(cli, pair, music):
    """The audio check fails after the tags are written."""
    mp3, aiff = pair
    original = aiff.read_bytes()
    sabotage = (
        "from rekordbox2plex.actions import LosslessTagCopy as m; "
        "import itertools; n = itertools.count(); "
        "m.audio_digest = lambda path: str(next(n)); "
        "from rekordbox2plex.__main__ import main; main()"
    )
    run = cli.python(sabotage, *DELETE, stdin="WRITE-TAGS\n")
    assert "audio (SSND) changed" in run.stdout + run.stderr
    assert mp3.exists() and aiff.read_bytes() == original
    assert sorted(p.name for p in music.iterdir()) == ["a.aiff", "a.mp3"]


def test_the_fixture_is_a_complete_file(pair):
    assert pair[1].read_bytes() == aiff_bytes("Stale")


def test_plex_is_only_asked_to_scan_when_told_to(cli, pair, music, plex_server):
    cli.env["PLEX_MEDIA_PATH_MAP"] = f"/data={music}"
    run = cli("lossless-tags", "--write", token="WRITE-TAGS")
    assert run.returncode == 0, run.stderr
    assert "Plex won't reflect the changes" in run.stdout
    assert "Queuing" not in run.stdout


def test_a_failed_copy_exits_with_an_error(cli, pair):
    mp3, aiff = pair
    cli.env["TAG_BACKUP_DIR"] = str(mp3)  # a file, so nothing can be backed up
    before = aiff.read_bytes()
    run = cli(*DELETE, token="WRITE-TAGS")
    assert run.returncode == 1 and "1 of 1 file(s) failed" in run.stderr
    assert aiff.read_bytes() == before and mp3.exists()
