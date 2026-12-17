"""Shared setup of the smoke tests

The configuration is set before the app is imported, because the app reads
it at import time. No test talks to last.fm or the BBC: these calls are
replaced by fakes.
"""
import html
import json
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

os.environ["SECRET_KEY"] = "smoke-test-key"
os.environ["LASTFM_API_KEY"] = "test-api-key"
os.environ["LASTFM_API_SECRET"] = "test-api-secret"
os.environ["SESSION_COOKIE_SECURE"] = "0"
os.environ.pop("LASTFM_SECRETS_FILE", None)
os.environ.pop("LASTFM_CALLBACK_URL", None)

import FlaskWebProject1.views as views  # noqa: E402
from FlaskWebProject1 import app  # noqa: E402


class FakePlayedTrack(object):
    """Looks like a pylast.PlayedTrack"""

    def __init__(self, artist, title, timestamp):
        self.track = type("Track", (), {
            "artist": type("Artist", (), {"name": artist})(),
            "title": title})()
        self.timestamp = timestamp


class FakeScheduleResponse(object):
    """Looks like the answer of the BBC schedule API"""

    def raise_for_status(self):
        pass

    def json(self):
        with open(views.TEST_SCHEDULE) as f:
            return json.load(f)


def hidden_value(page, field_id):
    """Value of the hidden input with the given id"""
    match = re.search(r'id="%s"\s+value="([^"]*)"' % field_id, page)
    assert match, "hidden field %s not found" % field_id
    return html.unescape(match.group(1))


def csrf_token(page):
    match = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page)
    assert match, "no CSRF token in the page"
    return match.group(1)


@pytest.fixture
def client():
    return app.test_client()


@pytest.fixture
def logged_in(client, monkeypatch):
    """A client that went through the last.fm login, and its CSRF token"""
    monkeypatch.setattr(views.pylast.SessionKeyGenerator,
                        "get_web_auth_session_key",
                        lambda self, url, token="": "fake-session-key")
    response = client.get("/?token=abc")
    assert response.status_code == 302
    page = client.get("/").get_data(as_text=True)
    assert "You're logged in" in page
    return client, csrf_token(page)
