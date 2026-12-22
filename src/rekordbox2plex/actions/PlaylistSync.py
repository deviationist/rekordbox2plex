from ..rekordbox.resolvers.playlist import (
    get_all_playlists as get_all_playlists_from_rekordbox,
    get_ignored_playlist_names,
    get_playlist_tracks,
)
from .. import config
from ..rekordbox.data_types import Playlist as RekordboxPlaylist
from ..plex.repositories.PlaylistRepository import (
    PlaylistRepository as PlexPlaylistRepository,
)
from ..plex.data_types import Track, PlexPlaylist, PlexPlaylists
from ..plex.resolvers.playlist import move_playlist_item
from ..mappers.TrackIdMapper import TrackIdMapper
from ..utils.progress_bar import progress_instance
from ..utils.logger import logger
from ..utils.reorder import plan_moves
from ..utils.helpers import progress_count
from ._ActionBase import ActionBase
from typing import AbstractSet, Dict, List, Literal, Tuple


class PlaylistSync(ActionBase):
    def __init__(self):
        super().__init__("Playlist sync")
        self.trackIdMapper = TrackIdMapper()
        self.deleted = 0
        self.created = 0
        self.updated = 0

    def sync(self) -> None:
        logger.info("[cyan]Attempting to synchronize Rekordbox playlists to Plex...")
        self.trackIdMapper.ensure_mappings()  # Ensure we have all tracks
        playlists_to_ignore = config.get_playlists_to_ignore()
        rb_playlists = get_all_playlists_from_rekordbox(playlists_to_ignore)
        plex_playlists = PlexPlaylistRepository().get_all_playlists()
        rb_playlists_count = len(rb_playlists)
        if rb_playlists_count == 0:
            logger.info("[cyan]No playlists in Rekordbox.")
        else:
            logger.info(
                f"[cyan]Found {len(rb_playlists)} playlists in Rekordbox, and {len(plex_playlists)} playlists in Plex, proceeding to sync them."
            )
            self.synchronize_playlists(rb_playlists, rb_playlists_count, plex_playlists)
        logger.info(
            f"[bold green]✔ Result: {self.deleted} deleted, {self.updated} updated, and {self.created} created."
        )
        if config.should_delete_orphaned_playlists():
            if rb_playlists_count == 0:
                # More likely a wrong, new or half-synced master.db than a library
                # without playlists, and it would delete every Plex playlist.
                logger.warning(
                    "[yellow]No Rekordbox playlists to sync — not deleting any "
                    "Plex playlists as orphaned."
                )
            else:
                self.delete_orphaned_playlists(
                    rb_playlists,
                    plex_playlists,
                    get_ignored_playlist_names(playlists_to_ignore),
                )
        logger.info(
            "[bold green]✔ Process complete! Rekordbox and Plex playlists should now be in sync!"
        )

    def synchronize_playlists(
        self,
        rb_playlists: List[RekordboxPlaylist],
        rb_playlists_count: int,
        plex_playlists: PlexPlaylists,
    ):
        with progress_instance() as progress:
            task = progress.add_task("", total=rb_playlists_count)
            for i, rb_playlist in enumerate(rb_playlists):
                count_string = progress_count(i, rb_playlists_count)
                progress.update(
                    task,
                    description=f'[cyan]({count_string}) Synchronizing Rekordbox playlist "{rb_playlist.name}"...',
                )
                plex_playlist = next(
                    (pl for pl in plex_playlists if pl.title == rb_playlist.name),
                    None,
                )

                if isinstance(plex_playlist, PlexPlaylist):
                    playlist_was_synced = self.sync_playlist_tracks(
                        rb_playlist, plex_playlist
                    )  # Make sure tracks are up to date
                    if playlist_was_synced:
                        progress.update(
                            task,
                            advance=1,
                            description=f"[bold green]({count_string}) ✔ Done! Playlist {rb_playlist.name} synchronized!",
                        )
                    else:
                        logger.debug(
                            f'Playlist "{rb_playlist.name}" already up to date.'
                        )
                        progress.update(task, advance=1)  # No Change
                else:
                    track_count = self.create_playlist(rb_playlist)
                    if isinstance(track_count, int):
                        progress.update(
                            task,
                            advance=1,
                            description=f'[bold green]({count_string}) ✔ Done! Playlist "{rb_playlist.name}" created with {track_count} tracks!',
                        )
                    else:
                        logger.debug(
                            f'Playlist "{rb_playlist.name}" not created since it is empty.'
                        )
                        progress.update(
                            task, advance=1
                        )  # Playlist not crated (most likely empty/no tracks inside)
            progress.update(
                task,
                description=f"[bold green]({count_string}) ✔ Done! {rb_playlists_count} Rekordbox playlists are synchronized with Plex!",
            )

    def resolve_plex_tracks_from_rb_playlist(
        self, rb_playlist: RekordboxPlaylist
    ) -> Tuple[List[Track], int]:
        """The playlist's Plex tracks, and how many of its Rekordbox tracks have
        no Plex match."""
        plex_items: List[Track] = []
        unmatched = 0
        rb_playlist_items = get_playlist_tracks(rb_playlist.id)
        if rb_playlist_items:
            for rb_playlist_item in rb_playlist_items:
                plex_item = self.trackIdMapper.resolve_plex_track_by_rb(
                    rb_playlist_item.id
                )
                if plex_item:
                    plex_items.append(plex_item.track_object)
                else:
                    unmatched += 1
        return plex_items, unmatched

    def create_playlist(self, rb_playlist: RekordboxPlaylist) -> int | Literal[False]:
        plex_items, _ = self.resolve_plex_tracks_from_rb_playlist(rb_playlist)
        track_count = len(plex_items)
        if track_count > 0:
            self.created += 1
            logger.debug(
                f'Creating playlist "{rb_playlist.name}" with {track_count} tracks'
            )
            # Counted either way, so a dry run's summary says what a real run
            # would do; only the write itself is skipped.
            if not self.dry_run:
                PlexPlaylistRepository().create_playlist(rb_playlist.name, plex_items)
            return track_count
        return False

    def add_items_to_playlist(
        self,
        plex_playlist_items_from_rb: List[Track],
        plex_playlist_existing_items: List[Track],
        plex_playlist: PlexPlaylist,
    ) -> bool:
        items_to_add = []
        for plex_item in plex_playlist_items_from_rb:
            in_playlist = self.exists_in_playlist(
                plex_item, plex_playlist_existing_items
            )
            if not in_playlist:
                items_to_add.append(plex_item)
        if len(items_to_add) > 0:
            if not self.dry_run:
                plex_playlist.addItems(items_to_add)
            return True
        return False

    def remove_items_from_playlist(
        self,
        plex_playlist_items_from_rb: List[Track],
        plex_playlist_existing_items: List[Track],
        plex_playlist: PlexPlaylist,
        unmatched: int = 0,
    ) -> bool:
        """Remove what the Rekordbox playlist doesn't hold.

        While some of the playlist's Rekordbox tracks have no Plex match
        (``unmatched``), a Plex track without a Rekordbox match may well be one of
        them, e.g. after a wrong folder mapping. Such tracks are kept."""
        items_to_remove = []
        kept = 0
        for plex_item in plex_playlist_existing_items:
            in_playlist = self.exists_in_playlist(
                plex_item, plex_playlist_items_from_rb
            )
            if in_playlist:
                continue
            if unmatched and not self.trackIdMapper.is_mapped(plex_item.ratingKey):
                kept += 1
                continue
            items_to_remove.append(plex_item)
        if kept:
            logger.warning(
                f'[yellow]Playlist "{plex_playlist.title}": kept {kept} Plex track(s) '
                f"with no Rekordbox match, since {unmatched} of its Rekordbox tracks "
                "have no Plex match either. Check the folder mappings."
            )
        if len(items_to_remove) > 0:
            if not self.dry_run:
                plex_playlist.removeItems(items_to_remove)
            return True
        return False

    def reorder_playlist(
        self, plex_playlist_items_from_rb: List[Track], plex_playlist: PlexPlaylist
    ) -> bool:
        """Put the playlist's tracks in Rekordbox order. Tracks that aren't in the
        Rekordbox playlist (kept ones) are not moved."""
        entries: Dict[int, List[int]] = {}
        current = []
        for item in self.resolve_playlist_tracks(plex_playlist):
            entries.setdefault(item.ratingKey, []).append(item.playlistItemID)
            current.append(item.playlistItemID)
        # A repeated track takes its entries in turn; one Plex lacks is left out.
        wanted = [
            entries[track.ratingKey].pop(0)
            for track in plex_playlist_items_from_rb
            if entries.get(track.ratingKey)
        ]
        moves = plan_moves(current, wanted)
        if moves:
            logger.debug(f'Moving {len(moves)} track(s) in "{plex_playlist.title}"')
        if not self.dry_run:
            for item_id, after in moves:
                move_playlist_item(plex_playlist, item_id, after)
        return bool(moves)

    def exists_in_playlist(self, plex_item: Track, existing_items: List[Track]):
        return next(
            (pl for pl in existing_items if pl.ratingKey == plex_item.ratingKey),
            None,
        )

    def resolve_playlist_tracks(self, plex_playlist: PlexPlaylist) -> List[Track]:
        return plex_playlist.items()

    def sync_playlist_tracks(
        self, rb_playlist, plex_playlist: PlexPlaylist
    ) -> str | bool:
        plex_playlist_items_from_rb, unmatched = (
            self.resolve_plex_tracks_from_rb_playlist(rb_playlist)
        )
        plex_playlist_existing_items = self.resolve_playlist_tracks(plex_playlist)
        if (
            len(plex_playlist_items_from_rb) == 0
            and len(plex_playlist_existing_items) == 0
        ):
            # Was unguarded: a --dry-run deleted every playlist empty on both
            # sides. --dry-run is a promise that nothing changes in Plex.
            logger.debug(f'Delete empty playlist "{plex_playlist.title}"')
            if not self.dry_run:
                plex_playlist.delete()
            self.deleted += 1
            return False
        did_add_items = self.add_items_to_playlist(
            plex_playlist_items_from_rb, plex_playlist_existing_items, plex_playlist
        )
        did_remove_items = self.remove_items_from_playlist(
            plex_playlist_items_from_rb,
            plex_playlist_existing_items,
            plex_playlist,
            unmatched,
        )
        if not self.dry_run and (did_add_items or did_remove_items):
            plex_playlist.reload()  # plexapi caches the items
        did_reorder = self.reorder_playlist(plex_playlist_items_from_rb, plex_playlist)
        if did_add_items or did_remove_items or did_reorder:
            self.updated += 1
            return True
        return False

    def delete_orphaned_playlists(
        self,
        rb_playlists: List[RekordboxPlaylist],
        plex_playlists: PlexPlaylists,
        ignored_names: AbstractSet[str] = frozenset(),
    ):
        """Delete the Plex playlists Rekordbox doesn't have. An ignored playlist is
        in Rekordbox, just not synced, so its Plex namesake stays."""
        orphaned_playlists = []
        for plex_playlist in plex_playlists:
            playlist_exists_in_rb = next(
                (pl for pl in rb_playlists if pl.name == plex_playlist.title), None
            )
            if not playlist_exists_in_rb and plex_playlist.title not in ignored_names:
                orphaned_playlists.append(plex_playlist)
        orphaned_playlists_count = len(orphaned_playlists)
        if orphaned_playlists_count > 0:
            logger.info(
                f"[cyan]Found {orphaned_playlists_count} orphaned playlist(s), deleting..."
            )
            for orphaned_playlist in orphaned_playlists:
                logger.debug(f'Delete playlist "{orphaned_playlist.title}"')
                if not self.dry_run:
                    orphaned_playlist.delete()
                self.deleted += 1
            logger.info(
                f"[bold green]✔{orphaned_playlists_count} orphaned playlist(s) deleted!"
            )
