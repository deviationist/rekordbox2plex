"""``parity`` against a synthetic Plex database and Rekordbox library."""

import json

import pytest


@pytest.fixture
def library(plex_db, rekordbox):
    """Three tracks that agree in both systems, one with an artist of its own."""
    plex_db.add_artist(1, "Host")
    plex_db.add_album(2, "Album", artist=1)
    plex_db.add_track(101, 2, "/music/1.aiff", "One")
    plex_db.add_track(102, 2, "/music/2.aiff", "Two", artist="Guest")
    plex_db.add_track(103, 2, "/music/3.aiff", "Three")
    rekordbox.add_artist(1, "Host")
    rekordbox.add_artist(2, "Guest")
    rekordbox.add_album(1, "Album", artist="1")
    for id, title, artist in ((1, "One", "1"), (2, "Two", "2"), (3, "Three", "1")):
        path = f"/music/{id}.aiff"
        rekordbox.add_track(id, path, title, ArtistID=artist, AlbumID="1")
    return rekordbox


def report(cli, *args):
    run = cli("parity", "--json", *args)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def differences(report):
    return [
        (m["ratingKey"], m["field"], m["plex"], m["rekordbox"])
        for m in report["mismatches"]
    ]


def plex_set(plex_db, id, **columns):
    with plex_db.connect() as con:
        for name, value in columns.items():
            con.execute(
                f"UPDATE metadata_items SET {name} = ? WHERE id = ?", (value, id)
            )


def test_matching_libraries_are_in_parity(cli, library):
    assert report(cli) == {
        "fields": ["title", "artist", "album"],
        "scanned": 3,
        "compared": 3,
        "ignored": 0,
        "mismatches": [],
        "plex_orphans": [],
        "rekordbox_orphans": [],
    }
    assert "Rekordbox and Plex are in parity" in cli("parity").stdout


def test_each_difference_is_reported_with_both_values(cli, library, plex_db):
    plex_set(plex_db, 101, title="Uno")
    plex_set(plex_db, 102, original_title="Somebody")
    found = report(cli)
    assert differences(found) == [
        (101, "title", "Uno", "One"),
        (102, "artist", "Somebody", "Guest"),
    ]
    assert found["mismatches"][0]["file"] == "/music/1.aiff"
    table = cli("parity").stdout
    assert "Uno" in table and "Somebody" in table
    assert "Mismatches: 2 across 2 track(s)" in table


def test_case_and_spacing_are_not_differences(cli, library, plex_db):
    plex_set(plex_db, 101, title="  oNE ")
    plex_set(plex_db, 2, title="ALBUM")
    assert differences(report(cli)) == []


def test_tracks_in_one_system_only_are_listed(cli, library, plex_db):
    plex_db.add_track(104, 2, "/music/plex.aiff", "Plex only")
    library.add_track(4, "/music/rb.aiff", "Rekordbox only", ArtistID="2")
    found = report(cli)
    assert found["compared"] == 3
    assert found["plex_orphans"] == [
        {"ratingKey": 104, "title": "Plex only", "file": "/music/plex.aiff"}
    ]
    assert found["rekordbox_orphans"] == [
        {
            "id": 4,
            "title": "Rekordbox only",
            "artist": "Guest",
            "path": "/music/rb.aiff",
        }
    ]
    assert "plex_orphans" not in report(cli, "--no-orphans")


def test_ignored_folders_are_left_out_on_both_sides(cli, library, plex_db):
    cli.env["REKORDBOX_FOLDER_PATHS_TO_IGNORE"] = "Memes"
    plex_db.add_track(104, 2, "/music/Memes/a.aiff", "Shared", artist="Wrong")
    library.add_track(4, "/music/Memes/a.aiff", "Shared")
    library.add_track(5, "/music/Memes/b.aiff", "Rekordbox only")
    found = report(cli)
    assert (found["scanned"], found["compared"], found["ignored"]) == (4, 3, 1)
    assert found["mismatches"] == found["rekordbox_orphans"] == []


def test_the_album_artist_is_compared_only_on_request(cli, library, plex_db):
    plex_set(plex_db, 1, title="Other host")
    fields = {m["field"] for m in report(cli)["mismatches"]}
    assert fields == {"artist"}  # tracks 101 and 103 have no artist of their own
    found = differences(report(cli, "--fields", "albumartist"))
    assert found == [
        (id, "albumartist", "Other host", "Host") for id in (101, 102, 103)
    ]


@pytest.mark.parametrize(
    "plex, flags, equal",
    [
        ("B, A", [], False),
        ("B, A", ["--split-artists"], True),
        ("B, A", ["--split-artists", "--split-artists-ordered"], False),
        ("A & B", ["--split-artists"], False),
        ("A & B", ["--split-artists", "--collab-extra-seps", "&"], True),
        ("A, C", ["--split-artists"], False),
        ("A", ["--split-artists"], False),
    ],
)
def test_artist_lists_can_be_compared_by_name(
    cli, library, plex_db, plex, flags, equal
):
    library.add_artist(3, "A, B")
    library.add_track(4, "/music/4.aiff", "Four", ArtistID="3", AlbumID="1")
    plex_db.add_track(104, 2, "/music/4.aiff", "Four", artist=plex)
    expected = [] if equal else [(104, "artist", plex, "A, B")]
    assert differences(report(cli, *flags)) == expected


def test_only_limits_the_check(cli, library, plex_db):
    for id in (101, 102):
        plex_set(plex_db, id, title="Changed")
    found = report(cli, "--only", "102")
    assert [d[0] for d in differences(found)] == [102]
    assert found["scanned"] == 1
    assert found["rekordbox_orphans"] == []  # the others weren't looked for


def test_folder_mappings_are_used(cli, library, plex_db):
    (cli.root / "folderMappings.json").write_text('{"/data": "/music"}')
    with plex_db.connect() as con:
        con.execute("UPDATE media_parts SET file = replace(file, '/music', '/data')")
    assert report(cli)["compared"] == 3


def test_a_running_plex_is_read_with_its_latest_changes(cli, library, plex_db):
    with plex_db.connect() as plex:
        plex.execute("PRAGMA journal_mode = WAL")
        plex.execute("UPDATE metadata_items SET title = 'New' WHERE id = 101")
        plex.commit()
        assert plex_db.path.with_name(plex_db.path.name + "-wal").stat().st_size
        assert differences(report(cli)) == [(101, "title", "New", "One")]


def test_nothing_is_written(cli, library, plex_db):
    plex_set(plex_db, 101, title="Uno")
    library.close()
    files = [plex_db.path, library.path]
    before = [f.read_bytes() for f in files]
    folders = [sorted(f.parent.iterdir()) for f in files]
    report(cli)
    cli("parity")
    assert [f.read_bytes() for f in files] == before
    assert [sorted(f.parent.iterdir()) for f in files] == folders
    assert cli("parity", "--write").returncode == 2  # there is no such option
