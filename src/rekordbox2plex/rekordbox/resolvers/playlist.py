from ..RekordboxDB import RekordboxDB
from typing import List, Literal, Set, Tuple
from ..data_types import Playlist, PlaylistTrack
from ...utils.logger import logger
from ...plex.resolvers.library import plex_playlist_flattening_delimiter


def get_playlist_tracks(playlist_id: int) -> List[PlaylistTrack] | Literal[False]:
    db = RekordboxDB()
    cursor = db.cursor

    query = """
    SELECT
        c.ID AS track_ID,
        c.Title AS track_Title
    FROM djmdSongPlaylist AS pl
    INNER JOIN
        djmdContent AS c
  		ON c.ID = pl.ContentID
    WHERE
        pl.PlaylistID = ?
        AND pl.rb_data_status = 0
        AND pl.rb_local_deleted = 0
        AND c.rb_data_status = 0
        AND c.rb_local_deleted = 0
        AND c.rb_file_id != 0
    ORDER BY
        pl.TrackNo
"""
    cursor.execute(query, (playlist_id,))
    rows = cursor.fetchall()
    if rows:
        tracks = []

        for row in rows:
            # Convert row to dict for easier handling
            row_dict = dict(row)
            tracks.append(
                PlaylistTrack(id=row_dict["track_ID"], title=row_dict["track_Title"])
            )
        return tracks
    return False


def resolve_playlist_name(playlist: dict, playlist_lookup: dict) -> str:
    """Resolve the full name of a playlist by traversing its parent hierarchy."""
    name_parts = [playlist["Name"]]
    parent_id = playlist.get("ParentID")
    while parent_id and parent_id != "root":
        parent_item = playlist_lookup.get(int(parent_id))
        if parent_item:
            parent_name = parent_item.get("Name")
            if parent_name:
                name_parts.append(parent_name)
                parent_id = playlist_lookup.get(int(parent_id), {}).get("ParentID")
            else:
                break
        else:
            break
    return plex_playlist_flattening_delimiter().join(reversed(name_parts))


def _read_playlists() -> List[Tuple[Playlist, int]]:
    """Every live playlist and folder, with its flattened name and track count."""
    db = RekordboxDB()
    cursor = db.cursor

    query = """
    SELECT
        p.ID AS PlaylistID,
        p.Name AS Name,
        ParentID,
        COUNT(sp.ID) AS TrackCount
    FROM
        djmdPlaylist AS p
    LEFT JOIN
        djmdSongPlaylist AS sp
        ON sp.PlaylistID = p.ID
        AND sp.rb_data_status = 0
        AND sp.rb_local_deleted = 0
    WHERE
        p.rb_data_status = 0
        AND p.rb_local_deleted = 0
    GROUP BY
        p.ID
"""
    cursor.execute(query)
    rows = [dict(row) for row in cursor.fetchall()]
    lookup = {int(row["PlaylistID"]): row for row in rows}
    return [
        (
            Playlist(id=row["PlaylistID"], name=resolve_playlist_name(row, lookup)),
            row["TrackCount"],
        )
        for row in rows
    ]


def _is_ignored(name: str, playlists_to_ignore: List[str]) -> bool:
    return any(ignore in name for ignore in playlists_to_ignore)


def _with_unique_names(playlists: List[Playlist]) -> List[Playlist]:
    """Tell playlists with the same flattened name apart, as Plex finds them by name:
    the oldest (lowest ID) keeps it, the next become "Name (2)", "Name (3)"..."""
    taken = {playlist.name for playlist in playlists}
    seen: Set[str] = set()
    unique = []
    for playlist in sorted(playlists, key=lambda p: int(p.id)):
        name = playlist.name
        if name in seen:
            number = 2
            while f"{name} ({number})" in taken:
                number += 1
            name = f"{name} ({number})"
            taken.add(name)
            logger.warning(
                f'[yellow]More than one Rekordbox playlist is called "{playlist.name}" '
                f'in Plex; syncing one of them as "{name}".'
            )
        seen.add(name)
        unique.append(Playlist(id=playlist.id, name=name))
    return unique


def get_all_playlists(playlists_to_ignore: List[str] = []) -> List[Playlist]:
    """The playlists to sync, by name: those with tracks that aren't ignored."""
    playlists = [
        playlist
        for playlist, track_count in _read_playlists()
        if track_count > 0 and not _is_ignored(playlist.name, playlists_to_ignore)
    ]
    playlists = _with_unique_names(playlists)
    playlists.sort(key=lambda x: x.name.lower())
    return playlists


def get_ignored_playlist_names(playlists_to_ignore: List[str]) -> Set[str]:
    """Names of the Rekordbox playlists the ignore list leaves out of the sync."""
    return {
        playlist.name
        for playlist, _ in _read_playlists()
        if _is_ignored(playlist.name, playlists_to_ignore)
    }
