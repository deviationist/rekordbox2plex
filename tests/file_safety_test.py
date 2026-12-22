"""The pieces that keep file edits recoverable: backups, completeness, atomicity."""

import pytest
from mutagen.aiff import AIFF
from mutagen.id3 import COMM, TIT2

from factories.audio import aiff_bytes, chunk, write_aiff, write_mp3
from rekordbox2plex.utils import aiff_chunks, backup
from rekordbox2plex.utils.aiff_chunks import incomplete_reason, read_name, rewrite_name
from rekordbox2plex.utils.backup import backup_file
from rekordbox2plex.utils.id3_tags import copy_id3_wholesale


def test_backups_are_never_overwritten(tmp_path):
    file, folder = tmp_path / "a", str(tmp_path / "backups")
    saved = []
    for content in (b"first", b"second", b"third"):
        file.write_bytes(content)
        saved.append(backup_file(str(file), folder))
    assert [open(p, "rb").read() for p in saved] == [b"first", b"second", b"third"]
    assert saved[0] == folder + str(file)


def test_identical_content_reuses_its_backup(tmp_path):
    file, folder = tmp_path / "a", str(tmp_path / "backups")
    saved = []
    for content in (b"first", b"second", b"first", b"second"):
        file.write_bytes(content)
        saved.append(backup_file(str(file), folder))
    assert saved[:2] == saved[2:]


def test_a_failed_backup_leaves_nothing_behind(tmp_path, monkeypatch):
    file, folder = tmp_path / "a", tmp_path / "backups"
    file.write_bytes(b"x")

    def disk_full(_src, dst):
        open(dst, "wb").write(b"par")
        raise OSError("No space left on device")

    monkeypatch.setattr(backup.shutil, "copy2", disk_full)
    with pytest.raises(OSError):
        backup_file(str(file), str(folder))
    assert [p for p in folder.rglob("*") if p.is_file()] == []


def test_a_complete_aiff_is_accepted(tmp_path):
    assert incomplete_reason(str(write_aiff(tmp_path / "a.aiff", "Name"))) is None


@pytest.mark.parametrize("length", [0, 11, 12, 40, 500, -1])
def test_a_cut_off_aiff_is_not_complete(tmp_path, length):
    file = tmp_path / "a.aiff"
    file.write_bytes(aiff_bytes()[:length])
    assert incomplete_reason(str(file)) is not None


def test_too_little_audio_for_the_frame_count_is_not_complete(tmp_path):
    """Sizes that agree with each other, as a tool that re-saved a partial file
    would leave them."""
    whole = aiff_bytes(frames=1000)
    comm = whole[12 : 12 + 8 + 18]
    body = b"AIFF" + comm + chunk(b"SSND", bytes(8 + 400))
    file = tmp_path / "a.aiff"
    file.write_bytes(chunk(b"FORM", body))
    assert "frame count" in incomplete_reason(str(file))


def test_a_blank_name_is_refused(tmp_path):
    file = write_aiff(tmp_path / "a.aiff", "Good")
    for blank in ("", "  "):
        with pytest.raises(ValueError):
            rewrite_name(str(file), blank, None)
    assert read_name(str(file)) == "Good"


def test_a_name_edit_that_damages_audio_is_discarded(tmp_path, monkeypatch):
    file = write_aiff(tmp_path / "a.aiff", "Good")
    original = file.read_bytes()
    pack = aiff_chunks.struct.pack
    # A wrong size on the new NAME chunk shifts everything after it.
    monkeypatch.setattr(
        aiff_chunks.struct, "pack", lambda f, n: pack(f, n + 2 if n == 3 else n)
    )
    with pytest.raises(ValueError):
        rewrite_name(str(file), "New", None)
    assert file.read_bytes() == original


def test_a_failed_name_edit_leaves_no_temp_file(tmp_path, monkeypatch):
    file = write_aiff(tmp_path / "a.aiff", "Good")

    def fail(_src, _dst):
        raise OSError("read-only file system")

    monkeypatch.setattr(aiff_chunks.os, "replace", fail)
    with pytest.raises(OSError):
        rewrite_name(str(file), "New", None)
    assert [p.name for p in tmp_path.iterdir()] == ["a.aiff"]


def test_a_planted_symlink_is_not_written_through(tmp_path):
    file = write_aiff(tmp_path / "a.aiff", "Good")
    victim = tmp_path / "victim"
    victim.write_text("untouched")
    (tmp_path / "a.aiff.r2p.tmp").symlink_to(victim)
    rewrite_name(str(file), "New", None)
    assert victim.read_text() == "untouched"
    assert read_name(str(file)) == "New" and not file.is_symlink()


def test_the_copy_replaces_every_old_frame(tmp_path):
    mp3 = write_mp3(tmp_path / "a.mp3", title="New")
    file = write_aiff(tmp_path / "a.aiff")
    old = AIFF(file)
    old.add_tags()
    old.tags.add(TIT2(encoding=3, text=["Old"]))
    old.tags.add(COMM(encoding=3, lang="eng", desc="", text=["old comment"]))
    old.save()
    copy_id3_wholesale(str(mp3), str(file))
    assert AIFF(file).tags.getall("COMM") == []


@pytest.mark.parametrize("version, frame", [(3, b"TYER"), (4, b"TDRC")])
def test_the_year_uses_the_frame_of_the_tags_version(tmp_path, version, frame):
    mp3 = write_mp3(tmp_path / "a.mp3", year="2019")
    file = write_aiff(tmp_path / "a.aiff")
    copy_id3_wholesale(str(mp3), str(file), v2_version=version)
    other = {b"TYER": b"TDRC", b"TDRC": b"TYER"}[frame]
    assert frame in file.read_bytes() and other not in file.read_bytes()
