"""Which artists ``artist-images`` touches."""

from types import SimpleNamespace

import pytest

from rekordbox2plex.actions import ArtistImageSync as module


@pytest.mark.parametrize(
    "overwrite, names", [(False, ["Bare"]), (True, ["Has", "Bare"])]
)
def test_existing_posters_are_left_alone_unless_overwriting(
    monkeypatch, overwrite, names
):
    artists = [
        SimpleNamespace(title="Has", ratingKey=1, thumb="/poster"),
        SimpleNamespace(title="Bare", ratingKey=2, thumb=None),
    ]
    section = SimpleNamespace(searchArtists=lambda: artists)
    monkeypatch.setattr(module, "get_music_library", lambda: (section, "Music"))
    monkeypatch.setattr(module, "get_only_rating_keys", lambda: None)
    action = module.ArtistImageSync.__new__(module.ArtistImageSync)
    action.overwrite, action.limit = overwrite, None
    assert [a.title for a in action._artists()] == names
