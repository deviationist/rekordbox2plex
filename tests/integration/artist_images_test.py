"""``artist-images`` against a fake Plex server and fake image services."""

import io

import pytest
from PIL import Image

from factories.fake_web import IMAGES, picture

TOKEN = "WRITE-IMAGES"
DEEZER = "api.deezer.com"


@pytest.fixture
def run(cli, rekordbox, plex_server, web):
    """Runs the command with free, name-based providers unless told otherwise."""
    cli.env["PLEX_ARTIST_IMAGE_PROVIDERS"] = "theaudiodb,deezer"

    def run(*args, token=TOKEN, exit_code=0):
        result = cli("artist-images", *args, token=token)
        assert result.returncode == exit_code, result.stderr
        return result.stdout + result.stderr

    return run


def test_dry_run_shows_the_image_and_uploads_nothing(run, plex_server, web):
    plex_server.add_artist(1, "Someone")
    web.deezer["Someone"] = web.add_image("someone.png")
    for flags in ([], ["--write", "--dry-run"]):
        assert web.add_image("someone.png") in run(*flags)
    assert plex_server.writes == []


def test_write_sets_missing_posters_only(run, plex_server, web):
    plex_server.add_artist(1, "Someone")
    plex_server.add_artist(2, "Has one", thumb="/thumb")
    plex_server.add_artist(3, "Unknown")
    for name in ("Someone", "Has one"):
        web.deezer[name] = web.add_image(f"{name}.png".replace(" ", ""))
    assert "Set posters on 1/1" in run("--write")
    assert plex_server.posters == {1: f"https://{IMAGES}/Someone.png"}
    assert len(plex_server.writes) == 1  # the poster, and nothing else
    assert "Set posters" not in run("--write")  # a second run has nothing to do
    assert len(plex_server.writes) == 1


@pytest.mark.parametrize("token", ["", "write-images", "yes"])
def test_write_needs_its_exact_token(run, plex_server, web, token):
    plex_server.add_artist(1, "Someone")
    web.deezer["Someone"] = web.add_image("a.png")
    run("--write", token=token, exit_code=1)
    assert plex_server.writes == []


def test_overwrite_only_and_limit_choose_the_artists(run, plex_server, web):
    for id in (1, 2, 3):
        plex_server.add_artist(id, f"Artist{id}", thumb="/thumb")
        web.deezer[f"Artist{id}"] = web.add_image(f"{id}.png")
    run("--write", "--overwrite", "--only", "2,3", "--limit", "1")
    assert set(plex_server.posters) == {2}
    run("--write", "--overwrite")
    assert set(plex_server.posters) == {1, 2, 3}


def test_the_first_provider_with_an_image_wins(run, plex_server, web):
    plex_server.add_artist(1, "Both")
    plex_server.add_artist(2, "Second")
    web.theaudiodb["Both"] = first = web.add_image("first.png")
    web.deezer.update(Both=web.add_image("no.png"), Second=web.add_image("yes.png"))
    run("--write")
    assert plex_server.posters == {1: first, 2: f"https://{IMAGES}/yes.png"}
    assert [q["q"] for q in web.asked(DEEZER)] == ["Second"]


def test_a_similar_name_is_not_accepted(run, plex_server, web):
    plex_server.add_artist(1, "Blue Room")
    web.deezer["Blue Man"] = web.theaudiodb["Red Room"] = web.add_image("a.png")
    assert "no match: 1" in run("--write")
    assert plex_server.posters == {}


@pytest.mark.parametrize("score, accepted", [(95, True), (60, False)])
def test_plexs_own_name_counts_when_it_is_sure(run, plex_server, web, score, accepted):
    plex_server.add_artist(1, "Prince Symbol", match=("Prince", None, score))
    web.deezer["Prince"] = web.add_image("a.png")
    run("--write")
    assert bool(plex_server.posters) == accepted


def test_fanarttv_uses_plexs_id_and_then_musicbrainz(cli, run, plex_server, web):
    cli.env["FANARTTV_API_KEY"] = "key"
    plex_server.add_artist(1, "Matched", match=("Matched", "id-plex", 100))
    plex_server.add_artist(2, "Searched")
    plex_server.add_artist(3, "Unsure")
    web.musicbrainz.update(Searched=("id-mb", 100), Unsure=("id-unsure", 50))
    web.fanarttv = {
        id: web.add_image(f"{id}.png") for id in ("id-plex", "id-mb", "id-unsure")
    }
    run("--write", "--providers", "fanarttv")
    assert plex_server.posters == {
        1: f"https://{IMAGES}/id-plex.png",
        2: f"https://{IMAGES}/id-mb.png",
    }
    searches = [q["query"] for q in web.asked("musicbrainz.org")]
    assert sorted(searches) == ['artist:"Searched"', 'artist:"Unsure"']


def test_a_blank_image_is_passed_over(run, plex_server, web):
    plex_server.add_artist(1, "Someone")
    web.theaudiodb["Someone"] = web.add_image("black.png", picture("black"))
    web.deezer["Someone"] = good = web.add_image("good.png")
    run("--write")
    assert plex_server.posters == {1: good}


def test_a_large_image_is_not_downloaded(run, plex_server, web):
    plex_server.add_artist(1, "Someone")
    web.deezer["Someone"] = web.add_image("large.png", bytes(60_000))
    run("--write")
    assert plex_server.posters
    assert [m for m, host, _ in web.requests if host == IMAGES] == ["HEAD"]


@pytest.mark.parametrize("status", [429, 500])
def test_a_failing_provider_falls_through_to_the_next(run, plex_server, web, status):
    plex_server.add_artist(1, "Someone")
    web.failing["www.theaudiodb.com"] = status
    web.deezer["Someone"] = web.add_image("a.png")
    run("--write")
    assert plex_server.posters


def test_a_rate_limit_is_told_apart_from_a_miss(run, plex_server, web):
    plex_server.add_artist(1, "Someone")
    web.failing[DEEZER] = 429
    assert "rate-limited (re-run may recover): 1" in run()


def test_one_refused_upload_does_not_stop_the_rest(run, plex_server, web):
    for id in (1, 2):
        plex_server.add_artist(id, f"Artist{id}")
        web.deezer[f"Artist{id}"] = web.add_image(f"{id}.png")
    plex_server.refuse_posters_for = {1}
    assert "Set posters on 1/2" in run("--write", exit_code=1)
    assert set(plex_server.posters) == {2}


def test_without_a_usable_provider_nothing_happens(run, plex_server, web):
    plex_server.add_artist(1, "Someone")
    providers = "fanarttv,discogs,spotify,nonsense"
    out = run("--write", "--providers", providers, exit_code=1)
    assert "No artist-image providers available" in out
    assert web.requests == plex_server.writes == []


# --- several artists in one name ------------------------------------------------


@pytest.fixture
def pair(plex_server, web):
    plex_server.add_artist(1, "Red, Blue")
    web.deezer["Red"] = web.add_image("red.png", picture("red", "darkred"))
    web.deezer["Blue"] = web.add_image("blue.png", picture("blue", "darkblue"))


def test_a_list_of_artists_is_left_alone_by_default(run, plex_server, pair):
    run("--write")
    assert plex_server.posters == {}


def test_primary_uses_the_first_artist(run, plex_server, pair):
    run("--write", "--collab-mode", "primary")
    assert plex_server.posters == {1: f"https://{IMAGES}/red.png"}


def test_collage_uploads_one_picture_of_both(cli, run, plex_server, pair):
    run("--write", "--collab-mode", "collage")
    poster = Image.open(io.BytesIO(plex_server.posters[1])).convert("RGB")
    assert poster.format is None and poster.size == (600, 600)
    left, right = poster.getpixel((150, 100)), poster.getpixel((450, 100))
    assert left[0] > 200 > 60 > left[2]
    assert right[2] > 200 > 60 > right[0]
    assert list((cli.root / "tmp").iterdir()) == []


SPLIT_ON_AND = ["--collab-mode", "primary", "--collab-extra-seps", "&"]


def test_a_name_with_an_ampersand_is_tried_whole_first(run, plex_server, web):
    plex_server.add_artist(1, "Above & Beyond")
    plex_server.add_artist(2, "Red & Blue")
    for name in ("Above & Beyond", "Above", "Red"):
        web.deezer[name] = web.add_image(f"{name.replace(' & ', '-')}.png")
    run("--write", *SPLIT_ON_AND)
    assert plex_server.posters == {
        1: f"https://{IMAGES}/Above-Beyond.png",
        2: f"https://{IMAGES}/Red.png",
    }


@pytest.mark.parametrize("status", [429, 500])
def test_a_name_is_not_split_because_a_provider_failed(run, plex_server, web, status):
    plex_server.add_artist(1, "Above & Beyond")
    web.failing["www.theaudiodb.com"] = status  # it might know the whole name
    web.deezer["Above"] = web.add_image("wrong.png")
    assert "re-run may recover): 1" in run("--write", *SPLIT_ON_AND)
    assert plex_server.posters == {}
    web.failing.clear()
    web.theaudiodb["Above & Beyond"] = right = web.add_image("right.png")
    run("--write", *SPLIT_ON_AND)
    assert plex_server.posters == {1: right}


def test_a_name_is_not_split_because_musicbrainz_failed(cli, run, plex_server, web):
    cli.env["FANARTTV_API_KEY"] = "key"
    plex_server.add_artist(1, "Above & Beyond")
    web.failing["musicbrainz.org"] = 503
    web.deezer["Above"] = web.add_image("wrong.png")
    out = run("--write", "--providers", "fanarttv,deezer", *SPLIT_ON_AND)
    assert "errors (re-run may recover): 1" in out
    assert plex_server.posters == {}


@pytest.mark.parametrize("mode", ["primary", "collage"])
def test_a_failed_lookup_of_one_artist_gives_no_poster(
    run, plex_server, web, pair, mode
):
    """Otherwise the second artist would stand in for the first."""
    web.failing_searches[DEEZER] = {"Red": 429}
    assert "rate-limited" in run("--write", "--collab-mode", mode)
    assert plex_server.posters == {}


def test_an_unknown_artist_in_a_list_is_left_out(run, plex_server, web, pair):
    del web.deezer["Red"]
    run("--write", "--collab-mode", "primary")
    assert plex_server.posters == {1: f"https://{IMAGES}/blue.png"}


@pytest.mark.parametrize("status", [200, 500])
def test_debug_output_does_not_show_api_keys(cli, run, plex_server, web, status):
    cli.env.update(FANARTTV_API_KEY="planted-one", THEAUDIODB_API_KEY="planted-two")
    plex_server.add_artist(1, "Someone", match=("Someone", "id", 100))
    for host in ("webservice.fanart.tv", "www.theaudiodb.com"):
        web.failing[host] = status
    out = run("-vv", "--providers", "fanarttv,theaudiodb")
    assert {"webservice.fanart.tv", "www.theaudiodb.com"} <= {
        h for _, h, _ in web.requests
    }
    assert "DEBUG" in out or "INFO" in out  # -vv was on
    assert "planted" not in out
