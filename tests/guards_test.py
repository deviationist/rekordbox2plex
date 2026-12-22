"""Small checks that destructive commands rely on."""

import pytest

from rekordbox2plex import config
from rekordbox2plex.utils import confirm, rb_db_safety
from rekordbox2plex.utils.media_paths import (
    parse_media_path_map,
    resolve_container_path,
    resolve_host_path,
)


@pytest.mark.parametrize(
    "typed, accepted",
    [("WIPE", True), ("wipe", False), ("", False), ("WIPE ", False), ("y", False)],
)
def test_only_the_exact_token_confirms(monkeypatch, typed, accepted):
    monkeypatch.setattr(confirm.Prompt, "ask", lambda *a, **k: typed)
    assert confirm.confirm_destructive("Sure?", "WIPE") is accepted


def test_ctrl_c_at_the_prompt_exits(monkeypatch):
    def interrupt(*_a, **_k):
        raise KeyboardInterrupt

    monkeypatch.setattr(confirm.Prompt, "ask", interrupt)
    with pytest.raises(SystemExit) as stop:
        confirm.confirm_destructive("Sure?", "WIPE")
    assert stop.value.code == 1


@pytest.mark.parametrize(
    "raw, names",
    [("", []), (",", []), ("A,", ["A"]), (" A , ,B ", ["A", "B"])],
)
def test_empty_ignore_items_are_dropped(monkeypatch, raw, names):
    monkeypatch.setenv("REKORDBOX_PLAYLISTS_TO_IGNORE", raw)
    assert config.get_playlists_to_ignore() == names


def test_media_paths_match_whole_folders_and_the_longest_prefix():
    mapping = parse_media_path_map("/data=/srv,/data/music=/mnt/tunes")
    assert resolve_host_path("/data/music/a.mp3", mapping) == "/mnt/tunes/a.mp3"
    assert resolve_host_path("/data/music2/a.mp3", mapping) == "/srv/music2/a.mp3"
    assert resolve_host_path("/database/a.mp3", mapping) is None
    assert resolve_container_path("/mnt/tunes/a.mp3", mapping) == "/data/music/a.mp3"
    assert resolve_container_path("/mnt/tunes2/a.mp3", mapping) is None


def test_a_malformed_media_path_map_is_refused():
    with pytest.raises(ValueError):
        parse_media_path_map("/data/music")


@pytest.fixture
def database(tmp_path):
    file = tmp_path / "master.db"
    file.write_bytes(b"db")
    return str(file)


def test_a_database_open_on_this_host_is_refused(database, monkeypatch):
    monkeypatch.setattr(rb_db_safety, "local_open_handle", lambda _: "rekordbox 42")
    with pytest.raises(rb_db_safety.DBNotQuiescent, match="rekordbox 42"):
        rb_db_safety.assert_db_quiescent(database, wait_seconds=0)


def test_a_database_that_is_changing_is_refused(database, monkeypatch):
    monkeypatch.setattr(rb_db_safety, "local_open_handle", lambda _: None)
    monkeypatch.setattr(rb_db_safety, "probe_stable", lambda *_: False)
    with pytest.raises(rb_db_safety.DBNotQuiescent, match="changed during"):
        rb_db_safety.assert_db_quiescent(database, wait_seconds=0)


def test_a_missing_database_is_refused(tmp_path):
    with pytest.raises(rb_db_safety.DBNotQuiescent, match="not found"):
        rb_db_safety.assert_db_quiescent(str(tmp_path / "none.db"), wait_seconds=0)
