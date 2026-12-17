"""
The flask application package.
"""

import logging
import os
import secrets

from flask import Flask
from flask_wtf.csrf import CSRFProtect

app = Flask(__name__)

# The secret key signs the session cookie (which holds the last.fm session
# key). It must never be committed: set SECRET_KEY in the environment.
_secret_key = os.environ.get("SECRET_KEY")
if not _secret_key:
    logging.getLogger(__name__).warning(
        "SECRET_KEY is not set: using a random key. Sessions are lost on "
        "restart and do not work with more than one worker process.")
    _secret_key = secrets.token_hex(32)
app.secret_key = _secret_key

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    # Set SESSION_COOKIE_SECURE=0 only for local development over plain HTTP.
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "1") != "0",
    # Pasted playlists are small: reject anything larger than 1 MB.
    MAX_CONTENT_LENGTH=1024 * 1024,
)

# Every POST needs a valid CSRF token, also the forms that are plain HTML.
csrf = CSRFProtect(app)


@app.after_request
def set_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    # The last.fm login token arrives as a URL parameter: never leak it.
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


import FlaskWebProject1.views  # noqa: E402,F401
