"""A local stand-in for the Plex HTTP API, for the real ``plexapi`` client.

It keeps tracks and playlists in memory, applies playlist writes to them, and
records every request that isn't a GET."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from xml.etree.ElementTree import Element, SubElement, tostring

from .plex_db import LIBRARY


class FakePlexServer:
    def __init__(self):
        self.tracks = {}  # rating key -> file path
        self.playlists = {}  # id -> {"title", "items": [(item id, rating key)]}
        self.writes = []
        self.unknown = []
        self._next = 5000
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

    def _id(self):
        self._next += 1
        return self._next

    def add_playlist(self, title, tracks):
        id = self._id()
        self.playlists[id] = {
            "title": title,
            "items": [(self._id(), t) for t in tracks],
        }
        return id

    def contents(self):
        """[(title, rating keys in order)], sorted by title."""
        return sorted(
            (p["title"], [t for _, t in p["items"]]) for p in self.playlists.values()
        )

    # --- XML ------------------------------------------------------------------

    def _track(self, parent, key, item=None):
        el = SubElement(
            parent,
            "Track",
            type="track",
            ratingKey=str(key),
            key=f"/library/metadata/{key}",
            title=f"Track {key}",
            originalTitle="Artist",
            parentRatingKey="1",
            parentTitle="Album",
            grandparentRatingKey="2",
            grandparentTitle="Artist",
            addedAt="1",
        )
        if item is not None:
            el.set("playlistItemID", str(item))
        media = SubElement(el, "Media", id=str(key))
        SubElement(media, "Part", id=str(key), file=self.tracks[key])

    def _playlist(self, parent, id):
        playlist = self.playlists[id]
        SubElement(
            parent,
            "Playlist",
            type="playlist",
            playlistType="audio",
            smart="0",
            ratingKey=str(id),
            key=f"/playlists/{id}/items",
            title=playlist["title"],
            leafCount=str(len(playlist["items"])),
        )

    def handle(self, method, target):
        """Returns the response element, or None for an unknown request."""
        url = urlsplit(target)
        args = {k: v[0] for k, v in parse_qs(url.query).items()}
        parts = url.path.strip("/").split("/")
        root = Element("MediaContainer", size="0")
        added = []
        if "uri" in args:
            added = [int(k) for k in args["uri"].rsplit("/", 1)[1].split(",")]

        match (method, *parts):
            case ("GET", ""):
                root.set("machineIdentifier", "fake")
                root.set("version", "1.40.0")
            case ("GET", "library"):
                pass
            case ("GET", "library", "sections"):
                SubElement(root, "Directory", key="1", type="artist", title=LIBRARY)
            case ("GET", "library", "sections", "1", "all"):
                for key in self.tracks:
                    self._track(root, key)
            case ("GET", "library", "metadata", key):  # plexapi fills in details
                self._track(root, int(key))
            case ("GET", "playlists"):
                for id in self.playlists:
                    self._playlist(root, id)
            case ("GET", "playlists", id, "items"):
                for item, key in self.playlists[int(id)]["items"]:
                    self._track(root, key, item)
            case ("GET", "playlists", id):
                self._playlist(root, int(id))
            case ("PUT", "playlists", id, "items", item, "move"):
                items = self.playlists[int(id)]["items"]
                entry = next(i for i in items if i[0] == int(item))
                items.remove(entry)
                order = [i[0] for i in items]
                at = order.index(int(args["after"])) + 1 if "after" in args else 0
                items.insert(at, entry)
            case ("POST", "playlists"):
                self._playlist(root, self.add_playlist(args["title"], added))
            case ("PUT", "playlists", id, "items"):
                self.playlists[int(id)]["items"] += [(self._id(), k) for k in added]
            case ("DELETE", "playlists", id):
                del self.playlists[int(id)]
            case ("DELETE", "playlists", id, "items", item):
                playlist = self.playlists[int(id)]
                playlist["items"] = [i for i in playlist["items"] if i[0] != int(item)]
            case _:
                return None
        root.set("size", str(len(root)))
        root.set("totalSize", str(len(root)))
        return root

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _respond(self):
                if self.command != "GET":
                    fake.writes.append((self.command, self.path))
                root = fake.handle(self.command, self.path)
                if root is None:
                    fake.unknown.append((self.command, self.path))
                body = b"" if root is None else tostring(root)
                self.send_response(404 if root is None else 200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_DELETE = _respond

            def log_message(self, *args):
                pass

        return Handler
