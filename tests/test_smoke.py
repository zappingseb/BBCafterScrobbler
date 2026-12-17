"""Smoke tests: every step of the app works, and the security rules hold"""
import os

import pytest
import requests

from conftest import (FakePlayedTrack, FakeScheduleResponse, app,
                      hidden_value, views)

PLAYLIST = (u"Spanky Wilson & The Quantic Soul Orchestra \u2013 Waiting For "
            u"Your Touch (Domu Remix) (Tru Thoughts) Rednosedistrikt \u2013 "
            u"Zmit feat Stefan Zmit (Hum Hum)")


def post(client, token, **data):
    data["csrf_token"] = token
    response = client.post("/", data=data)
    return response, response.get_data(as_text=True)


# --- start page and login -------------------------------------------------

def test_start_page_asks_for_login(client):
    response = client.get("/")
    page = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Please login first" in page
    assert ("https://www.last.fm/api/auth/?api_key=test-api-key"
            "&amp;cb=http%3A%2F%2Flocalhost%2Fhome") in page


def test_security_headers(client):
    headers = client.get("/").headers
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "no-referrer"


def test_login_stores_session_and_drops_token_from_url(logged_in):
    client, _ = logged_in
    with client.session_transaction() as session:
        assert session["session_key"] == "fake-session-key"


def test_logout(logged_in):
    client, token = logged_in
    _, page = post(client, token, logout="logout")
    assert "Please login first" in page


def test_post_without_csrf_token_is_refused(logged_in):
    client, _ = logged_in
    assert client.post("/", data={"logout": "logout"}).status_code == 400


def test_debug_is_off():
    assert not app.debug


# --- last.fm credentials --------------------------------------------------

def test_secrets_are_not_read_from_static_folder(tmp_path, monkeypatch):
    secrets_file = tmp_path / "test_pylast.yaml"
    secrets_file.write_text(u"api_key: x\napi_secret: y\n")
    monkeypatch.delenv("LASTFM_API_KEY")
    monkeypatch.delenv("LASTFM_API_SECRET")

    # outside of the static folder the file is used
    assert views.get_secret_dict(str(secrets_file)) == {
        "api_key": "x", "api_secret": "y"}

    # inside of the static folder it is refused
    monkeypatch.setattr(app, "static_folder", str(tmp_path))
    assert views.get_secret_dict(str(secrets_file)) == {}


def test_missing_credentials_give_a_message(client, monkeypatch, tmp_path):
    monkeypatch.delenv("LASTFM_API_KEY")
    monkeypatch.delenv("LASTFM_API_SECRET")
    monkeypatch.setenv("LASTFM_SECRETS_FILE", str(tmp_path / "missing.yaml"))
    response = client.get("/")
    assert response.status_code == 200
    assert "not configured" in response.get_data(as_text=True)


def test_no_secrets_file_in_static_folder():
    for folder, _, files in os.walk(app.static_folder):
        for name in files:
            assert not name.endswith((".yaml", ".yml", ".env")), \
                "%s can be downloaded by anybody" % os.path.join(folder, name)


# --- BBC schedule ---------------------------------------------------------

def test_episodes_of_a_day(logged_in, monkeypatch):
    client, token = logged_in
    requested = []

    def fake_get(self, url, **kwargs):
        requested.append(url)
        return FakeScheduleResponse()

    monkeypatch.setattr(views.requests.Session, "get", fake_get)
    _, page = post(client, token, dt="12/15/2020", radiostation="6music")

    assert requested == [
        "https://www.bbc.co.uk/6music/programmes/schedules/2020/12/15.json"]
    assert 'id="webmenu"' in page
    assert 'window.location.hash = "episodefinder";' in page


@pytest.mark.parametrize("day, message", [
    ("01/01/2099", "future"),
    ("garbage", "Not a valid date"),
])
def test_wrong_dates_are_refused(logged_in, monkeypatch, day, message):
    client, token = logged_in
    monkeypatch.setattr(views.requests.Session, "get", None)  # must not run
    response, page = post(client, token, dt=day, radiostation="6music")
    assert response.status_code == 200
    assert message in page


def test_bbc_error_gives_a_message(logged_in, monkeypatch):
    client, token = logged_in

    def fake_get(self, url, **kwargs):
        raise requests.exceptions.HTTPError("404")

    monkeypatch.setattr(views.requests.Session, "get", fake_get)
    response, page = post(client, token, dt="12/15/2020",
                          radiostation="6music")
    assert response.status_code == 200
    assert "did not provide a schedule" in page


def test_unknown_station_is_never_requested(logged_in, monkeypatch):
    client, token = logged_in
    monkeypatch.setattr(views.requests.Session, "get", None)  # must not run
    response, page = post(client, token, dt="12/15/2020",
                          radiostation="../../evil")
    assert response.status_code == 200
    assert "did not provide a schedule" in page


# --- songs of an episode and scrobbling -----------------------------------

@pytest.fixture
def episode_page(logged_in, monkeypatch):
    """The page with the songs of the first episode of the test schedule"""
    client, token = logged_in
    monkeypatch.setattr(views.requests.Session, "get",
                        lambda self, url, **kwargs: FakeScheduleResponse())
    _, page = post(client, token, dt="12/15/2020", radiostation="6music")
    episodes = hidden_value(page, "hiddentype")

    monkeypatch.setattr(
        views.pylast.User, "get_recent_tracks",
        lambda self, **kwargs: [
            FakePlayedTrack("Art<script>", "Title 1", "1700000000"),
            FakePlayedTrack("Artist 2", "Title 2", "1700000300")])
    _, page = post(client, token, webmenu="0", hiddentype=episodes)
    return client, token, episodes, page


def test_songs_of_an_episode_are_escaped(episode_page):
    _, _, _, page = episode_page
    assert "Art&lt;script&gt; - Title 1" in page
    assert "Art<script>" not in page


def test_scrobble_songs(episode_page, monkeypatch):
    client, token, _, page = episode_page
    scrobbled = []
    monkeypatch.setattr(views.pylast.LastFMNetwork, "scrobble_many",
                        lambda self, tracks: scrobbled.extend(tracks))

    _, page = post(client, token, songs=["0", "1"],
                   hiddensongs=hidden_value(page, "hiddensongs"))

    assert "Successfully Scrobbled" in page
    assert scrobbled == [
        {"artist": "Art<script>", "title": "Title 1",
         "timestamp": 1700000000},
        {"artist": "Artist 2", "title": "Title 2",
         "timestamp": 1700000300}]


@pytest.mark.parametrize("data", [
    {"webmenu": "99"},
    {"webmenu": "x", "hiddentype": "no json"},
    {"webmenu": "0", "hiddentype": None},
])
def test_tampered_episode_does_not_crash(episode_page, data):
    client, token, episodes, _ = episode_page
    data.setdefault("hiddentype", episodes)
    data = {key: value for key, value in data.items() if value is not None}
    response, page = post(client, token, **data)
    assert response.status_code == 200
    assert "No Songs found" in page


@pytest.mark.parametrize("data", [
    {"songs": ["7"]},
    {"songs": ["a"]},
    {"songs": ["0"], "hiddensongs": "{"},
    {"songs": ["0"], "hiddensongs": '[{"title": 1}]'},
    {"songs": ["0"], "hiddensongs": None},
])
def test_tampered_song_list_is_not_scrobbled(episode_page, monkeypatch, data):
    client, token, _, page = episode_page
    scrobbled = []
    monkeypatch.setattr(views.pylast.LastFMNetwork, "scrobble_many",
                        lambda self, tracks: scrobbled.extend(tracks))
    data.setdefault("hiddensongs", hidden_value(page, "hiddensongs"))
    data = {key: value for key, value in data.items() if value is not None}

    response, page = post(client, token, **data)

    assert response.status_code == 200
    assert "Problems scrobbling" in page
    assert scrobbled == []


# --- playlist parser ------------------------------------------------------

def test_parse_playlist_with_labels():
    _, songs = views.TextParser().deparse_txt(PLAYLIST, False)
    assert songs == [
        {"artist": "Spanky Wilson & The Quantic Soul Orchestra",
         "title": "Waiting For Your Touch Domu Remix"},
        {"artist": "Rednosedistrikt", "title": "Zmit feat Stefan Zmit"}]


def test_parse_playlist_by_lines_keeps_special_characters():
    text = u"Bj\u00f6rk - J\u00f3ga\nno track in this line\nH\u00e2vard - Song"
    _, songs = views.TextParser().deparse_txt(text, True)
    assert songs == [{"artist": u"Bj\u00f6rk", "title": u"J\u00f3ga"},
                     {"artist": u"H\u00e2vard", "title": "Song"}]


def test_parse_and_scrobble_playlist(logged_in, monkeypatch):
    client, token = logged_in
    scrobbled = []
    monkeypatch.setattr(views.pylast.LastFMNetwork, "scrobble_many",
                        lambda self, tracks: scrobbled.extend(tracks))

    _, page = post(client, token, input_text=PLAYLIST)
    assert "Your parse songs" in page

    _, page = post(client, token, songs=["0", "1"],
                   hiddensongs=hidden_value(page, "hiddensongs"))
    assert "Successfully Scrobbled" in page
    assert [track["artist"] for track in scrobbled] == [
        "Spanky Wilson & The Quantic Soul Orchestra", "Rednosedistrikt"]
    assert all(isinstance(track["timestamp"], int) for track in scrobbled)


def test_playlist_without_songs(logged_in):
    client, token = logged_in
    _, page = post(client, token, input_text="nothing", hackbox="True")
    assert "No Songs found in your list" in page
