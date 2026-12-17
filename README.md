# ![image](FlaskWebProject1/static/images/both_logos.png) BBC After Scrobbler

A tool to make you scrobble whole BBC Radio shows after the emisson to last.fm

This is a flask app that was built for the Azure Cloud. The app was hosted at
http://myfirstflask.azurewebsites.net, which is no longer online.

## Python 3 dependencies

The app needs Python 3.10 or newer. The dependencies are listed in
`requirements.txt`:

* Flask
* Flask-WTF
* WTForms
* [pylast](https://github.com/pylast/pylast)
* requests
* PyYAML

## Installation

```
python3 -m venv venv
venv/bin/pip install -r requirements.txt
```

## Configuration

The app is configured with environment variables. Never commit these values.

| Variable | Meaning |
| --- | --- |
| `SECRET_KEY` | Long random string that signs the session cookie. Without it, a random key is created at every start. |
| `LASTFM_API_KEY` | API key of your [last.fm API account](https://www.last.fm/api/account/create). |
| `LASTFM_API_SECRET` | Shared secret of your last.fm API account. |
| `LASTFM_SECRETS_FILE` | Optional. Path of a yaml file with `api_key` and `api_secret`, used instead of the two variables above. Default: `lastfm_secrets.yaml` in the root of the repository. The file must not be inside the `static` folder. |
| `LASTFM_CALLBACK_URL` | Optional. Public URL of the app that last.fm sends the user back to after the login. Default: the URL of the request. |
| `SESSION_COOKIE_SECURE` | Set to `0` only for local development without HTTPS. |
| `FLASK_DEBUG` | Set to `1` only for local development. The debugger must never be reachable from the internet. |

## Run locally

```
SECRET_KEY=... LASTFM_API_KEY=... LASTFM_API_SECRET=... SESSION_COOKIE_SECURE=0 venv/bin/python runserver.py
```

The app then runs at http://localhost:5555.

## Tests

The smoke tests run every step of the app. They do not need a last.fm
account, because the calls to last.fm and the BBC are replaced by fakes.

```
venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m pytest tests
```

GitHub Actions runs the same tests and a check of the dependencies for known
vulnerabilities on every push to `master` and every pull request
(`.github/workflows/smoke-test.yml`).

## Usage

To use the app four steps are needed.

1) Login to last.fm via the button

2) Select a radio station and a date to find all episodes of that station at
a certain day:

![Usage first](FlaskWebProject1/static/images/screen1.JPG)

3) Choose a radio station and get the scrobbles.

![Usage second](FlaskWebProject1/static/images/screen2.JPG)

4) Select the songs to scrobble and Send them to last.fm. They will be send
including the timestamp.

![Usage last](FlaskWebProject1/static/images/screen3.JPG)


