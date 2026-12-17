
"""
Flask App for BBC After Scrobbler

author: Sebastian Wolf
description: This is the view file generating the substantial
    view from the index.html File

Steps of the workflow:

    * Check if the user is logged in
    * Login the user via last.fm and put session_key into session
    * Check if a songlist was sent
    ** Scrobble songs from list
    * Check if an episode was sent
    ** Get the songs of this episode and display them
    * Check if a BBC Radio station and time were sent
    ** Generate a list of episodes to be displayed in a form
"""
__author__ = "Sebastian Wolf"
__copyright__ = "Copyright 2017, BBCAfterSCrobbler"
__license__ = "https://www.apache.org/licenses/LICENSE-2.0"
__version__ = "0.0.1"
__maintainer__ = "Sebastian Wolf"
__email__ = "sebastian@mail-wolf.de"
__status__ = "Production"


import calendar
import time
from datetime import date, datetime
from urllib.parse import urlencode

from flask import redirect, render_template, request, session, url_for
from FlaskWebProject1 import app
import os
import json
from flask_wtf import FlaskForm
from wtforms import DateField, SelectField, ValidationError, TextAreaField
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import pylast
from pylast import NetworkError, WSError
import yaml
import re

# Root of the repository (one level above this package)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Fallback schedule that is shipped with the app
TEST_SCHEDULE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "static", "tests", "yesterday.json")


class BBCScheduleError(Exception):
    """The schedule of a BBC radio station could not be loaded"""


def get_secret_dict(secrets_file=None):
    """Read the last.fm API credentials

    The environment variables LASTFM_API_KEY and LASTFM_API_SECRET win.
    Otherwise a yaml file with the keys ``api_key`` and ``api_secret`` is
    read: the file named in LASTFM_SECRETS_FILE, or ``lastfm_secrets.yaml``
    in the root of the repository.

    The file must never be placed in the ``static`` folder, because
    everything in there can be downloaded by anybody.
    """
    doc = dict()

    if secrets_file is None:
        secrets_file = os.environ.get(
            "LASTFM_SECRETS_FILE",
            os.path.join(BASE_DIR, "lastfm_secrets.yaml"))

    static_dir = os.path.realpath(app.static_folder)
    if os.path.realpath(secrets_file).startswith(static_dir + os.sep):
        app.logger.error("Refusing to read last.fm secrets from the public "
                         "static folder: %s", secrets_file)
    elif os.path.isfile(secrets_file):
        with open(secrets_file, "r") as f:
            loaded = yaml.safe_load(f)
        if isinstance(loaded, dict):
            doc = loaded

    for env_name, key in (("LASTFM_API_KEY", "api_key"),
                          ("LASTFM_API_SECRET", "api_secret")):
        if os.environ.get(env_name):
            doc[key] = os.environ[env_name]

    return doc


def lastfm_configured():
    doc = get_secret_dict()
    return bool(doc.get("api_key")) and bool(doc.get("api_secret"))


def lastfm_login_url():
    """URL of the last.fm web authentication for this app"""
    callback = os.environ.get("LASTFM_CALLBACK_URL") or \
        url_for("home", _external=True)
    return "https://www.last.fm/api/auth/?" + urlencode(
        {"api_key": get_secret_dict().get("api_key", ""), "cb": callback})


@app.context_processor
def inject_login_url():
    return dict(login_url=lastfm_login_url())

def validate_it(form, chain):
    """ Function to validate if no future date was sent

    :param form: Any Flaskform from the app
    :type form: FlaskForm

    :param chain: Data of the flaskform in a chained format

    :return: Raise Validationerror if date is in the future
    """

    # chain.data is None if the date could not be parsed. In this case
    # the DateField already reports the error itself.
    if chain.data is not None and chain.data > date.today():
        raise ValidationError("Please do not use a date in the future")


try:
    # WTForms 3.3 and newer: choices as tuples are deprecated
    from wtforms.fields.choices import SelectChoice as _choice
except ImportError:
    # Older WTForms (the newest one for Python 3.10) only knows tuples
    def _choice(value, label):
        return (value, label)


class Textfield(FlaskForm):

    input_text = TextAreaField("TextList")

class DateForm(FlaskForm):
    """ Generate a dateform in american date format

    This generates a date selecter that will be rendered
    by Jquery UI as a DatePicker later on (see static/templates/index.html)

    """
    dt = DateField("datepick", format="%m/%d/%Y", validators=[validate_it])


class BBCStationList(FlaskForm):
    """BBC Station List Dropdown Form

    This generates a select field were a single BBC Station
    can be selected by the user

    Names of BBC stations can be found at:

        https://github.com/duckduckgo/zeroclickinfo-spice/blob/master/lib/DDG/Spice/BBC.pm
    """

    radiostation = SelectField(
        'Radio Station',
        choices=[_choice("radio1", "BBC Radio 1 London"),
                 _choice("radio2", "BBC Radio2"),
                 _choice("radio3", "BBC Radio3"),
                 _choice("6music", "BBC6 Music"),
                 _choice("1xtra", "BBC 1xtra")]
    )


class GetterOfIt(object):
    """Class to access BBC Stations API

    """
    # Path of the schedule per radio station. Only these stations can
    # be requested, whatever the browser sends.
    STATION_PATHS = {
        "radio1": "bbcone/programmes/schedules/london",
        "radio2": "radio2/programmes/schedules",
        "radio3": "radio3/programmes/schedules",
        "radio4": "radio4/programmes/schedules/fm",
        "6music": "6music/programmes/schedules",
        "1xtra": "1xtra/programmes/schedules",
    }

    def get_bbc_json(self, day, radiostation_name):
        """Accessing a JSON file provided by the BBC API as
        described at

        http://www.bbc.co.uk/blogs/radiolabs/2008/05/helping_machines_play_with_pro.shtml

        :param day: The day of the schedule

        :type day: datetime.date

        :param radiostation_name: A BBC Radio Station name in short format
            as it can be used by the API

        :return: imagelist, hidden_content

            imagelist: A List of episodes pid, title and subtitle
                Each episode is a dictionary with these fields

            hidden_content: A string of the list of data which contains dictionaries with the following fields
                per dictionary:

                * title = Name of the episode
                * subtitle = Subtitle of the episode
                * start = Starting time
                * end = Ending time
                * radio = radio station name

        :raises BBCScheduleError: if the station is unknown or the BBC
            did not send a usable schedule
        """

        if radiostation_name not in self.STATION_PATHS:
            raise BBCScheduleError("Unknown radio station")

        url = "https://www.bbc.co.uk/{0}/{1}.json".format(
            self.STATION_PATHS[radiostation_name],
            day.strftime('%Y/%m/%d'))

        # start requests session
        s = requests.Session()

        # Define a Retry Element to have the possibility to
        retries = Retry(total=1,
                        backoff_factor=0.1,
                        status_forcelist=[500, 502, 503, 504])

        s.mount('https://', HTTPAdapter(max_retries=retries))

        # Get the json from the specific radiostation by using the
        # BBC API
        try:
            response = s.get(url, timeout=10)
            response.raise_for_status()
            my_json = response.json()
        except requests.exceptions.ConnectionError:
            with open(TEST_SCHEDULE) as f:
                my_json = json.load(f)
        except (requests.exceptions.RequestException, ValueError) as error:
            raise BBCScheduleError(str(error))

        try:
            # Parse a short list of station information
            imagelist = self._receive_images(my_json)

            # Get a large list of the stations information
            hidden_content = self._receive_hidden(my_json)
        except (KeyError, TypeError) as error:
            raise BBCScheduleError("Unexpected schedule format: %r" % error)

        # Return both lists as strings (json.dumps)
        return imagelist, hidden_content

    def _receive_images(self, my_json):
        """ Derive a short dictionary with BBC Episode information

        :param my_json: Dictionary of the JSON Provided by the BBC Station API

        :return: imagelist

            A List of episodes pid, title and subtitle

            Each episode is a dictionary with these fields
        """

        my_images=list()
        for episode in my_json["schedule"]["day"]["broadcasts"]:

            my_images.append(
                [episode["programme"]["image"]["pid"],
                 episode["programme"]["display_titles"]["title"],
                 episode["programme"]["display_titles"]["subtitle"]
                 ])

        return my_images

    def _receive_hidden(self, my_json):
        """ Read out essential data for each episode in a BBC JSON

        :param my_json: Dictionary containing a JSON from the BBC API

        :return: json.dumps(list_of_data)

            A string of the list of data which contains dictionaries with the following fields
            per dictionary:

                * title = Name of the episode
                * subtitle = Subtitle of the episode
                * start = Starting time
                * end = Ending time
                * radio = radio station name
        """
        list_of_data = list()
        for episode in my_json["schedule"]["day"]["broadcasts"]:
            list_of_data.append(
                {"title":episode["programme"]["display_titles"]["title"],
                 "subtitle":episode["programme"]["display_titles"]["subtitle"],
                 "end":episode["end"],
                 "start":episode["start"],
                 "radio":my_json["schedule"]["service"]["key"],
                 }
            )

        return json.dumps(list_of_data)


class TextParser():

    def deparse_txt(self,list_of_artist_track,splittype,
                    exceptions=None):
        if not exceptions:
            exceptions = ["Remix", "Reprise", "Edit","Mix","Dubplate"]

        flatten = lambda l: [item for sublist in l for item in sublist]

        list_of_artist_track = list_of_artist_track.replace(u'\u2013', '-')
        list_of_artist_track = list_of_artist_track.replace(u'\u2019', "'")

        list_of_artist_track = list_of_artist_track.replace("by Robert Luis","by Robert Luis (Tru Thoughts)")

        list_of_artist_track = list_of_artist_track.splitlines()

        if splittype:

            list_of_artist_track = [
                [part.strip() for part in element.split("-")]
                for element in list_of_artist_track]

            # Lines without "Artist - Track" cannot be scrobbled
            list_of_artist_track = [
                track for track in list_of_artist_track
                if len(track) > 1 and track[0] and track[1]]

        else:

            list_of_artist_track = [element for element in list_of_artist_track if not element == '' or not element == " "]

            list_of_artist_track = flatten([line_file.split("-") for line_file in list_of_artist_track])


            for entry in exceptions:
                pattern = "".join(["(?:", re.escape(entry), r")(\))"])
                out_pat = "".join([entry,"|)"])
                list_of_artist_track = [re.sub(pattern, out_pat, entry) for entry in list_of_artist_track]


            list_of_artist_track = flatten([re.split(r"(?<!\|)(\))", entry) for entry in list_of_artist_track])


            # Delete ending brackets
            list_of_artist_track = [element for element in list_of_artist_track if element != ")"]

            list_of_artist_track = [
                [list_of_artist_track[i].strip().strip("|"),
                 "".join(list_of_artist_track[i+1].strip().split("(")[
                     0:list_of_artist_track[i+1].count("(")
                 ]).strip().replace("|","").strip(")")]
                   for i in range(0, len(list_of_artist_track)-1, 2)]


            list_of_artist_track = [var for var in list_of_artist_track if len(var)>0]



        song_tuples = [(i," -+- ".join([track[0],track[1]]))
                                   for i,track in enumerate(list_of_artist_track)]

        songlist_form_hidden_data = [{"title":track[1],
                                   "artist":track[0]}
                                                 for track in list_of_artist_track]
        return song_tuples, songlist_form_hidden_data

class LastFMDataGetter():
    """ A class to derive basic connectivities with
    the last.fm API

    On init it connects to the last.fm API with a session key

    Without a session key it will cause a WSError
    """

    def __init__(self):
        doc = get_secret_dict()

        self.network = pylast.LastFMNetwork(
            api_key=doc.get("api_key", ""),
            api_secret=doc.get("api_secret", ""),
            session_key=session.get('session_key') or 'notset')

    def derive_track_dict(self,
                          jsonstring,
                          index):
        """Derive a list of tracks played by a specific BBC radio station
        in a specific time range

        Tasks:
            * Get the episode information
            * Convert the timestrings
            * Convert the radio station name to last.fm user account name
            * Derive the tracks by using pylast.get_recent_tracks

        :param jsonstring: A dictionary of BBC radio station episode information
            containing dictinaries. It is normally produced by
            :func:`GetterOfIt._receive_hidden`

        :param index: The number of the element of the list in the jsonstring that
            shall be used for calling the API

        :type index: int

        :return: tracks

            A list of last.fm PlayedTracks (pylast.Track) elements
            that were played in the time range of the defined
            episode

        :rtype: list
        """

        data_list = json.loads(jsonstring)
        data_dict = data_list[int(index)]

        # Rename the radio station to BBC user Names

        if data_dict["radio"]=="bbcone":
            radio = "BBCRadio1"
        elif data_dict["radio"]=="radio3":
            radio = "BBCRadio3"
        else:
            radio = "".join(["bbc",data_dict["radio"]])

        # Convert the datestrings of start and end of the episode to UTC

        start = datetime.strptime(data_dict["start"], "%Y-%m-%dT%H:%M:%SZ")
        end = datetime.strptime(data_dict["end"], "%Y-%m-%dT%H:%M:%SZ")
        utc_start = calendar.timegm(start.utctimetuple())
        utc_end = calendar.timegm(end.utctimetuple())

        # Derive the tracks from pylast
        lastfm_user = self.network.get_user(radio)
        tracks = lastfm_user.get_recent_tracks(time_from=utc_start,
                                               time_to=utc_end,limit=1000)

        return tracks

    def derive_episode_text(self,jsonstring, index):
        """ Derive a string for the name of the episode plus the time
        it was played at to be displayed in the app

        :param jsonstring: A dictionary of BBC radio station episode information
            containing dictinaries. It is normally produced by
            :func:`GetterOfIt._receive_hidden`

        :param index: The number of the element of the list in the jsonstring that
            shall be used for calling the API

        :type index: int

        :return: An information string for the episode

            Like "Jamie Cullum - Friday Night show - Friday, March 20 2016 20:00"
        """
        data_list = json.loads(jsonstring)
        data_dict = data_list[int(index)]
        return " ".join([data_dict["title"]," - ",
                           data_dict["subtitle"]," on ",
                           str(datetime.strptime(data_dict["start"],
                                              "%Y-%m-%dT%H:%M:%SZ").strftime(
                               '%A, %d %b %Y %H:%M'))])

    def derive_form_data(self, hiddenjson, index):
        """ From basic BBC Episode information + an index of the episode
        derive the songs played in two formats and the name+Playtime

        Tasks:

            * Derive a list of tracks of the episode by pylast
            * In case the list is not empty generate a list with
            ** title
            ** artist
            ** timestamp
            * and another list with
            ** counter(i), "artist - title"

            The first list shall go in the hidden content of a flaskform. The second list
            is displayed to the user to select songs

            * Derive the name of the episode which songs are displayed

        :param hiddenjson: A dictionary of BBC radio station episode information
            containing dictinaries. It is normally produced by
            :func:`GetterOfIt._receive_hidden`

        :param index: The number of the element of the list in the jsonstring that
            shall be used for calling the API

        :type index: int

        :return: song_tuples, songlist_form_hidden_data, episode_string

        """
        try:
            tracklist = self.derive_track_dict(hiddenjson, index)

            song_tuples = [(i, " - ".join([track.track.artist.name,
                                           track.track.title]))
                           for i, track in enumerate(tracklist)]

            songlist_form_hidden_data = [{"title": track.track.title,
                                          "artist": track.track.artist.name,
                                          "timestamp": track.timestamp}
                                         for track in tracklist]

        except (WSError, NetworkError) as error:
            app.logger.warning("Could not load tracks from last.fm: %s", error)
            song_tuples = []
            songlist_form_hidden_data = ""

        return song_tuples, songlist_form_hidden_data, \
               self.derive_episode_text(hiddenjson,index)

    def scrobble_from_json(self, jsonstring="", indeces=list(), has_timestamp=True):
        """From a json of Songs and a list of indeces scrobble songs to the last.fm API

        This uses pylast.scrobble_many to simply scrobbe a list of songs from a jsonstring
        that contains these songs and a list of indeces which songs to take from that list

        :param jsonstring: A json put into a string. the json was compiled by :func:`songlist_form_hidden_data

        :param indeces: A list of integers telling which elements to take from the songlist and scrobble them

        :return: The list of songs as "Artist - Title - Timestamp" to be displayed in the app
        """
        # The song list comes back from the browser, so it can contain
        # anything. Everything that is not a proper list of songs is refused.
        try:
            data_list = json.loads(jsonstring)
            songs = [data_list[index] for index in indeces]
            has_timestamp = "timestamp" in songs[0]

            if has_timestamp:
                tracklist = [{"title": str(song["title"]),
                              "artist": str(song["artist"]),
                              "timestamp": int(song["timestamp"])}
                             for song in songs]
            else:
                now = int(time.time())
                tracklist = [{"title": str(song["title"]),
                              "artist": str(song["artist"]),
                              "timestamp": now}
                             for song in songs]
        except (ValueError, TypeError, KeyError, IndexError) as error:
            app.logger.warning("Invalid song list received: %r", error)
            return False

        try:
            self.network.scrobble_many(tracks=tracklist)

            if has_timestamp:
                scrobbling_list = [" - ".join([
                    track["artist"],
                    track["title"],
                    datetime.fromtimestamp(track["timestamp"]
                    ).strftime('%Y-%m-%d %H:%M')
                ]) for track in tracklist]
            else:
                scrobbling_list = [" - ".join([
                    track["artist"],
                    track["title"]]) for track in tracklist]
        except (WSError, NetworkError, KeyError,
                ValueError, OverflowError, OSError) as d:
            app.logger.warning("Scrobbling failed: %s", d)
            scrobbling_list = False

        return scrobbling_list

class LoginCheck(object):
    """ Class to perform Login at the last.fm API

    This class just carries one function that checks if a login
    has to be performed or already was performed.

    """
    def check(self,the_session_key, lastfm_token):
        """ Depending on the existence of a session key or lastfm_token
        tell the app if the user is logged in or not

        :param the_session_key: A session key derived by pylast.SessionKeyGenerator

        :param lastfm_token: A token derived by calling the last.fm API as
            on http://www.last.fm/api/webauth

        :return: True (user is logged in) | False (user not logged in)
        """

        # Derive secret API key and API secret form yaml file
        doc = get_secret_dict()

        # If a session_key is there
        if the_session_key is not None:
            return True
        else:
            # If a token was provided
            if lastfm_token is not None:

                network = pylast.LastFMNetwork(
                    api_key=doc.get("api_key", ""),
                    api_secret=doc.get("api_secret", ""),
                    username=doc.get("username", ""))

                # Create a session key by using pylast
                try:
                    sk_gen = pylast.SessionKeyGenerator(network)
                    session_key = sk_gen.get_web_auth_session_key(url=None,
                                                                  token=lastfm_token)
                except (WSError, NetworkError):
                    return False

                session["session_key"] = session_key

                return True

            else:
                return False


def render_index(**context):
    """Render the index page with the values every view needs"""
    context.setdefault("title", 'BBC last.fm - ')
    context.setdefault("year", datetime.now().year)
    return render_template('index.html', **context)


@app.route('/', methods=['post', 'get'])
@app.route('/home', methods=['post', 'get'])
def home():

    logged_in = False

    # Generate a starting formula using WTF Forms
    form = DateForm()
    form2 = BBCStationList()
    form3 = Textfield()

    if not lastfm_configured():
        return render_index(
            episodes=list(),
            superstring="The last.fm API key of this app is not configured",
            no_bbc="True"
        )

    index_of_episode = request.form.get('webmenu', None)

    indeces_of_songs = request.form.getlist('songs')

    lastfm_token = request.args.get('token',None)

    the_session_key = session.get("session_key", None)

    logout = request.form.get('logout', None)

    if logout:
        session.pop("session_key", None)
        the_session_key = None

    # Check if the user generated a login session key
    login_checker = LoginCheck()

    logged_in = login_checker.check(the_session_key, lastfm_token)

    # Do not keep the one-time login token in the address bar
    if lastfm_token is not None and request.method == "GET":
        return redirect(url_for("home"))

    # In case the user is logged in already
    if logged_in:

        # If a BBC episode was sent via POST
        if index_of_episode is not None:

            # get the hidden data of the BBC episode
            hiddenjson = request.form.get('hiddentype', None)
            last_fm_getter = LastFMDataGetter()

            # Derive the songs of the BBC episode. The data comes back
            # from the browser and can be anything.
            try:
                song_tuples, songlist_form_hidden_data, songlist_episode = \
                    last_fm_getter.derive_form_data(hiddenjson,index_of_episode)
            except (ValueError, TypeError, KeyError, IndexError) as error:
                app.logger.warning("Invalid episode received: %r", error)
                song_tuples = []

            if len(song_tuples)<1:
                return render_index(
                    form=form,
                    form2=form2,
                    superstring="No Songs found on last.fm",
                    logged_in=logged_in,
                    set_tab="songchoose"
                )
            else:
                return render_index(
                    form=form,
                    form2=form2,
                    songlist_episode=songlist_episode,
                    songlist_form_data=song_tuples,
                    songlist_hidden_data=json.dumps(songlist_form_hidden_data),
                    logged_in=logged_in,
                    set_tab="songchoose"
                )
        # Check if a list of songs was selected by
        # the user and send via POST
        elif len(indeces_of_songs) > 0:

            # Get the hiddenjson containing song infos
            hiddenjson = request.form.get('hiddensongs', None)

            scrobbling_list = False

            if hiddenjson is not None:
                try:
                    # convert indeces to integer
                    indeces_of_songs = [int(song) for song in indeces_of_songs]
                except ValueError:
                    indeces_of_songs = []

                if indeces_of_songs:
                    # Connect to last.fm and scrobble songs
                    last_fm_getter = LastFMDataGetter()
                    scrobbling_list = last_fm_getter.scrobble_from_json(
                        hiddenjson, indeces_of_songs)

            if scrobbling_list:
                return render_index(
                    form=form,
                    form2 = form2,
                    superstring = "Successfully Scrobbled",
                    scrobbling_list = scrobbling_list,
                    logged_in=logged_in
                )
            else:
                return render_index(
                    form=form,
                    form2 = form2,
                    superstring = "Problems scrobbling, click Refresh",
                    logged_in=logged_in
                )

        # Check if a date and BBC Radio station were selected and
        # send via POST
        elif form.is_submitted() and form.dt.raw_data:

            # Wrong or future dates are shown as errors in the form
            if not form.validate():
                return render_index(
                    form=form,
                    form2=form2,
                    form3=form3,
                    episodes=list(),
                    logged_in=logged_in,
                    set_tab="episodefinder"
                )

            my_getter = GetterOfIt()
            try:
                imagelist, hiddenjson = my_getter.get_bbc_json(
                    day=form.dt.data,
                    radiostation_name=form2.radiostation.data)
            except BBCScheduleError as error:
                app.logger.warning("BBC schedule not available: %s", error)
                return render_index(
                    form=form,
                    form2=form2,
                    superstring="The BBC did not provide a schedule "
                                "for this station and day",
                    logged_in=logged_in
                )

            return render_index(
                form=form,
                form2 = form2,
                episodes= imagelist,
                hiddendata = str(hiddenjson),
                logged_in=logged_in,
                set_tab="episodefinder"
            )

        elif form3.is_submitted() and form3.input_text.data:


            text=form3.input_text.data
            text_parser = TextParser()
            checkit = request.form.get("hackbox",False)
            checkit = bool(checkit)
            if checkit:
                hackbox = "checked"
            else:
                hackbox = None
            song_tuples, songlist_form_hidden_data = text_parser.deparse_txt(text,checkit)
            if len(song_tuples)<1:
                return render_index(
                    superstring="No Songs found in your list",
                    logged_in=logged_in,
                    set_tab="songchoose",
                    hackbox=hackbox,
                    no_bbc="True"
                )
            else:
                form3.input_text.data = text
                return render_index(
                    form3=form3,
                    songlist_episode="Your parse songs:",
                    songlist_form_data=song_tuples,
                    songlist_hidden_data=json.dumps(songlist_form_hidden_data),
                    logged_in=logged_in,
                    set_tab="songchoose",
                    no_bbc="True",
                    hackbox=hackbox
                )

        else:
            return render_index(
                form=form,
                form2=form2,
                form3=form3,
                episodes=list(),
                logged_in=logged_in
            )
    # Not logged in
    else:
        return render_index(
            episodes=list(),
            superstring="Please login first",
            supersubstring="explain",
            no_bbc="True"
        )
