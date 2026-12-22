import json

import random

import pytest


@pytest.fixture
def library(rekordbox, plex_server):
    """Rekordbox tracks 1-4, in Plex as 101-104."""
    for i in range(1, 5):
        rekordbox.add_track(i, f"/music/{i}.mp3")
        plex_server.tracks[100 + i] = f"/music/{i}.mp3"
    return rekordbox


def test_nested_playlists_are_created_with_flattened_names(cli, library, plex_server):
    library.add_folder(10, "Sets")
    library.add_folder(11, "2026", parent=10)
    library.add_playlist(12, "Warm-up", [1, 2], parent=11)
    library.add_playlist(13, "Loose", [3])
    library.add_playlist(14, "Nothing here", [])
    run = cli("playlists")
    assert run.returncode == 0, run.stderr
    assert plex_server.contents() == [
        ("Loose", [103]),
        ("Sets/2026/Warm-up", [101, 102]),
    ]


def test_an_existing_playlist_gains_and_loses_tracks(cli, library, plex_server):
    library.add_playlist(10, "Mix", [1, 3])
    plex_server.add_playlist("Mix", [101, 102])
    cli("playlists")
    assert plex_server.contents() == [("Mix", [101, 103])]


def test_a_second_run_changes_nothing(cli, library, plex_server):
    library.add_playlist(10, "Mix", [1, 2])
    cli("playlists")
    plex_server.writes.clear()
    cli("playlists")
    assert plex_server.writes == []


def test_dry_run_writes_nothing(cli, library, plex_server):
    cli.env["DELETE_ORPHANED_PLAYLISTS"] = "true"
    library.add_playlist(10, "New", [1])
    library.add_playlist(11, "Mix", [1, 3])
    plex_server.add_playlist("Mix", [102])
    plex_server.add_playlist("Orphan", [104])
    run = cli("playlists", "--dry-run", "-v")
    assert "1 updated, and 1 created" in run.stderr + run.stdout
    assert plex_server.writes == []


def test_folder_mappings_translate_plex_paths(cli, library, plex_server):
    mappings = cli.root / "folderMappings.json"
    mappings.write_text(json.dumps({"/data/plex": "/music"}))
    plex_server.tracks = {101: "/data/plex/1.mp3"}
    library.add_playlist(10, "Mix", [1])
    cli("playlists")
    assert plex_server.contents() == [("Mix", [101])]


# --- orphans ------------------------------------------------------------------


@pytest.mark.parametrize(
    "enabled, left", [("true", ["Kept"]), ("false", ["Gone", "Kept"])]
)
def test_orphans_are_deleted_only_when_enabled(
    cli, library, plex_server, enabled, left
):
    cli.env["DELETE_ORPHANED_PLAYLISTS"] = enabled
    library.add_playlist(10, "Kept", [1])
    plex_server.add_playlist("Kept", [101])
    plex_server.add_playlist("Gone", [102])
    cli("playlists")
    assert [title for title, _ in plex_server.contents()] == left


def test_an_empty_rekordbox_library_deletes_no_playlists(cli, library, plex_server):
    cli.env["DELETE_ORPHANED_PLAYLISTS"] = "true"
    plex_server.add_playlist("By hand", [101])
    run = cli("playlists")
    assert plex_server.writes == []
    assert "not deleting" in run.stdout + run.stderr


@pytest.mark.parametrize("ignore", ["Private", "Private,", " , Private"])
def test_an_ignored_playlist_is_neither_synced_nor_deleted(
    cli, library, plex_server, ignore
):
    cli.env["DELETE_ORPHANED_PLAYLISTS"] = "true"
    cli.env["REKORDBOX_PLAYLISTS_TO_IGNORE"] = ignore
    library.add_playlist(10, "Private", [1])
    library.add_playlist(11, "Shared", [2])
    plex_server.add_playlist("Private", [103])
    plex_server.add_playlist("Orphan", [104])
    cli("playlists")
    assert plex_server.contents() == [("Private", [103]), ("Shared", [102])]


# --- tracks without a match ---------------------------------------------------


def test_a_broken_folder_mapping_empties_no_playlist(cli, library, plex_server):
    library.add_playlist(10, "Mix", [1, 2])
    plex_server.add_playlist("Mix", [101, 102])
    plex_server.tracks = {k: f"/elsewhere/{k}.mp3" for k in plex_server.tracks}
    run = cli("playlists")
    assert plex_server.contents() == [("Mix", [101, 102])]
    assert "Check the folder mappings" in run.stdout + run.stderr


def test_only_tracks_without_a_match_are_kept(cli, library, plex_server):
    """Track 2 has no match in Plex, so 102 may be it. 103 is known to be another
    track that isn't in the playlist."""
    library.add_playlist(10, "Mix", [1, 2])
    plex_server.add_playlist("Mix", [101, 102, 103])
    plex_server.tracks[102] = "/elsewhere/2.mp3"
    cli("playlists")
    assert plex_server.contents() == [("Mix", [101, 102])]


def test_a_foreign_track_is_removed_when_all_tracks_match(cli, library, plex_server):
    library.add_playlist(10, "Mix", [1])
    plex_server.tracks[199] = "/elsewhere/unknown.mp3"
    plex_server.add_playlist("Mix", [101, 199])
    cli("playlists")
    assert plex_server.contents() == [("Mix", [101])]


# --- wipe ---------------------------------------------------------------------


@pytest.mark.parametrize("token, left", [("wipe", 1), ("", 1), ("WIPE", 0)])
def test_wipe_needs_its_exact_token(cli, library, plex_server, token, left):
    plex_server.add_playlist("Mix", [101])
    run = cli("playlists", "--wipe", token=token)
    assert len(plex_server.playlists) == left
    assert run.returncode == (1 if left else 0)


# --- order and state ------------------------------------------------------------


def test_tracks_keep_their_rekordbox_order(cli, library, plex_server):
    library.add_playlist(10, "Mix", [])
    with library.connect() as con:
        for track, no in ((3, 3), (1, 1), (2, 2)):
            library.add_entry(con, 10, track, no)
    cli("playlists")
    assert plex_server.contents() == [("Mix", [101, 102, 103])]


@pytest.mark.parametrize(
    "existing, result",
    [
        ([103, 101, 104, 102], [101, 102, 103, 104]),  # reordered in Rekordbox
        ([102, 103, 104], [101, 102, 103, 104]),  # track added at the top
        ([104, 199, 103, 102, 101], [101, 102, 103, 104]),  # with a removal
    ],
)
def test_an_existing_playlist_follows_the_rekordbox_order(
    cli, library, plex_server, existing, result
):
    plex_server.tracks[199] = "/elsewhere/unknown.mp3"
    library.add_playlist(10, "Mix", [1, 2, 3, 4])
    plex_server.add_playlist("Mix", existing)
    cli("playlists")
    assert plex_server.contents() == [("Mix", result)]
    plex_server.writes.clear()
    cli("playlists")
    assert plex_server.writes == []


@pytest.mark.parametrize(
    "existing",
    [
        [101, 101, 102],  # only the order is wrong
        [101, 102],  # one copy missing
        [102],
        [101, 102, 101, 101, 101],  # surplus copies
        [103, 103, 103],  # a repeated track that doesn't belong
    ],
)
def test_a_repeated_track_keeps_each_of_its_places(cli, library, plex_server, existing):
    library.add_playlist(10, "Mix", [1, 2, 1])
    plex_server.add_playlist("Mix", existing)
    cli("playlists")
    assert plex_server.contents() == [("Mix", [101, 102, 101])]
    plex_server.writes.clear()
    cli("playlists")
    assert plex_server.writes == []


def test_random_playlists_end_up_as_in_rekordbox(cli, library, plex_server):
    pick = random.Random(7)
    expected = []
    for n in range(40):
        tracks = pick.choices([1, 2, 3, 4], k=pick.randint(1, 8))
        library.add_playlist(100 + n, f"Mix {n:02}", tracks)
        plex_server.add_playlist(
            f"Mix {n:02}", pick.choices([101, 102, 103, 104], k=pick.randint(1, 8))
        )
        expected.append((f"Mix {n:02}", [100 + t for t in tracks]))
    cli("playlists")
    assert plex_server.contents() == expected
    plex_server.writes.clear()
    cli("playlists")
    assert plex_server.writes == []


CLAIMS = ("Result:", "in sync", "synchronized", "completed", "eleted!", "Deleted")


@pytest.mark.parametrize("wipe", [[], ["--wipe"]], ids=["sync", "wipe"])
def test_a_dry_run_never_says_it_changed_something(cli, library, plex_server, wipe):
    cli.env["DELETE_ORPHANED_PLAYLISTS"] = "true"
    library.add_playlist(10, "Mix", [1, 2])
    plex_server.add_playlist("Mix", [102, 101])
    plex_server.add_playlist("Orphan", [101])
    out = cli("playlists", "--dry-run", "-v", *wipe).stdout
    assert "Nothing was changed in Plex" in out
    assert [claim for claim in CLAIMS if claim in out] == []
    out = cli("playlists", "-v", *wipe, token="WIPE").stdout
    assert "completed!" in out and "Nothing was changed" not in out


def test_dry_run_reports_a_reorder_without_doing_it(cli, library, plex_server):
    library.add_playlist(10, "Mix", [1, 2])
    plex_server.add_playlist("Mix", [102, 101])
    run = cli("playlists", "--dry-run", "-v")
    assert "1 updated" in run.stdout + run.stderr
    assert plex_server.writes == []


def test_a_track_deleted_from_the_playlist_is_not_synced(cli, library, plex_server):
    library.add_playlist(10, "Mix", [1])
    with library.connect() as con:
        library.add_entry(con, 10, 2, 2, deleted=1)
    cli("playlists")
    assert plex_server.contents() == [("Mix", [101])]


def test_changes_still_in_the_wal_are_seen(cli, library, plex_server):
    with library.connect() as open_elsewhere:
        open_elsewhere.execute("SELECT count(*) FROM djmdPlaylist").fetchone()
        library.add_playlist(10, "Mix", [1])
        cli("playlists")
    assert plex_server.contents() == [("Mix", [101])]


def test_playlists_with_the_same_name_do_not_overwrite_each_other(
    cli, library, plex_server
):
    cli.env["DELETE_ORPHANED_PLAYLISTS"] = "true"
    library.add_folder(10, "Sets")
    library.add_playlist(13, "Mix", [3], parent=10)
    library.add_playlist(12, "Mix", [2], parent=10)
    library.add_playlist(11, "Sets/Mix", [1])
    library.add_playlist(14, "Sets/Mix (2)", [4])
    library.add_playlist(9, "Sets/Mix", [])
    run = cli("playlists")
    assert "More than one Rekordbox playlist" in run.stdout + run.stderr
    assert plex_server.contents() == [
        ("Sets/Mix", [101]),
        ("Sets/Mix (2)", [104]),
        ("Sets/Mix (3)", [102]),
        ("Sets/Mix (4)", [103]),
    ]
    plex_server.writes.clear()
    cli("playlists")
    assert plex_server.writes == []
