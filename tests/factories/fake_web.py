"""A local stand-in for MusicBrainz and the artist-image services.

``redirect_requests`` runs inside the program under test: it sends each request for
another host here, as ``/<host>/<path>``."""

import io
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from PIL import Image

IMAGES = "images.example"


def redirect_requests():
    """Does nothing unless a test uses the ``web`` fixture."""
    fake = os.environ.get("FAKE_WEB_URL")
    if not fake:
        return
    import requests

    send = requests.Session.request

    def request(self, method, url, *args, **kwargs):
        parts = urlsplit(url)
        if parts.hostname != "127.0.0.1":
            url = f"{fake}/{parts.netloc}{parts.path}"
            if parts.query:
                url += f"?{parts.query}"
        return send(self, method, url, *args, **kwargs)

    requests.Session.request = request


def picture(color, second=None) -> bytes:
    """A PNG in two halves, or in one plain color if ``second`` is not given."""
    image = Image.new("RGB", (80, 80), color)
    if second:
        image.paste(second, (0, 40, 80, 80))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


class FakeWeb:
    def __init__(self):
        self.deezer = {}  # name in the search result -> image URL
        self.theaudiodb = {}  # the same
        self.fanarttv = {}  # MBID -> image URL
        self.musicbrainz = {}  # name -> (MBID, score)
        self.images = {}  # path -> bytes
        self.failing = {}  # host -> HTTP status
        self.failing_searches = {}  # host -> {search text: HTTP status}
        self.requests = []  # (method, host, query)
        self.unknown = []
        self._http = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.url = f"http://127.0.0.1:{self._http.server_port}"
        self._thread = threading.Thread(
            target=self._http.serve_forever, args=(0.01,), daemon=True
        )
        self._thread.start()

    def close(self):
        self._http.shutdown()
        self._http.server_close()
        self._thread.join(timeout=5)

    def add_image(self, name, data=None) -> str:
        """Returns the image's URL."""
        self.images[f"/{name}"] = data or picture("red", "darkred")
        return f"https://{IMAGES}/{name}"

    def asked(self, host):
        return [query for _, h, query in self.requests if h == host]

    def _answer(self, host, path, args):
        """The response: bytes, something to send as JSON, or None if unknown."""
        match host:
            case "images.example":
                return self.images.get(path)
            case "musicbrainz.org":
                name = args["query"].removeprefix('artist:"').removesuffix('"')
                found = self.musicbrainz.get(name)
                artists = [{"id": found[0], "score": found[1]}] if found else []
                return {"artists": artists}
            case "webservice.fanart.tv":
                url = self.fanarttv.get(path.rsplit("/", 1)[1])
                return {"artistthumb": [{"url": url}] if url else []}
            case "api.deezer.com":
                hits = self._search(self.deezer, args["q"])
                return {"data": [{"name": n, "picture_xl": u} for n, u in hits]}
            case "www.theaudiodb.com" if path.endswith("/search.php"):
                hits = self._search(self.theaudiodb, args["s"])
                found = [{"strArtist": n, "strArtistThumb": u} for n, u in hits]
                return {"artists": found or None}
            case "www.theaudiodb.com" if path.endswith("/artist-mb.php"):
                return {"artists": None}
        return None

    @staticmethod
    def _search(entries, text):
        """Fuzzy, like the real ones: any shared word is a hit."""
        words = set(text.lower().split())
        return [(n, u) for n, u in entries.items() if words & set(n.lower().split())]

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _respond(self):
                url = urlsplit(self.path)
                host, _, path = url.path.lstrip("/").partition("/")
                args = {k: v[0] for k, v in parse_qs(url.query).items()}
                fake.requests.append((self.command, host, args))
                status, body = fake.failing.get(host, 200), b""
                for text, code in fake.failing_searches.get(host, {}).items():
                    if text in args.values():
                        status = code
                if status == 200:
                    answer = fake._answer(host, f"/{path}", args)
                    if answer is None:
                        fake.unknown.append((self.command, self.path))
                        status = 404
                    elif isinstance(answer, bytes):
                        body = answer
                    else:
                        body = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            do_GET = do_HEAD = do_POST = _respond

            def log_message(self, *args):
                pass

        return Handler
