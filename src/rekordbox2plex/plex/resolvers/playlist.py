from .library import get_music_library
from typing import Optional

from ..data_types import PlexPlaylist, PlexPlaylists


def get_playlist(playlist_id: int) -> PlexPlaylist:
    music_library, _ = get_music_library()
    return music_library.fetchItem(playlist_id)


def get_all_playlists() -> PlexPlaylists:
    music_library, _ = get_music_library()
    return music_library.playlists(smart=False) or []


def move_playlist_item(
    playlist: PlexPlaylist, item_id: int, after: Optional[int]
) -> None:
    """Move one entry after another, or to the top when ``after`` is None.

    Both are playlist item ids. plexapi's own ``moveItem`` and ``removeItems`` look
    entries up by track, so they can't tell a repeated track's entries apart."""
    key = f"{playlist.key}/items/{item_id}/move"
    if after is not None:
        key += f"?after={after}"
    server = playlist._server
    server.query(key, method=server._session.put)


def remove_playlist_item(playlist: PlexPlaylist, item_id: int) -> None:
    """Remove one entry, by its playlist item id."""
    server = playlist._server
    server.query(f"{playlist.key}/items/{item_id}", method=server._session.delete)
