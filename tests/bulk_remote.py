r"""A local stand-in for the Poly Haven API and file hosts, for the bulk download tests. Pure Python.

Serves, on 127.0.0.1: /assets (the asset list), /files/<slug>, /dl/<path> (files, with Range), /thumb/<slug>.webp and
/milestones (Remote.milestones, 404 while it is None, after Remote.milestones_delay seconds, or one byte every
Remote.milestones_trickle seconds).
Built from real assets of a read-only library (env PHA_TEST_LIBRARY, default C:\tmp\phassets): their info.json gives the
asset-list entry and the real /files structure; the 1K files and the .blend are the real local files (so a background
Blender can really build an asset from them), every other resolution is synthetic bytes of a small deterministic size.
Knobs: Remote.fail (paths that answer 500), Remote.gone (paths that answer 404), Remote.slow (seconds slept per 64 KB
chunk of a path), Remote.stall (path -> bytes of the real body sent before the answer stalls, connection left open),
Remote.hits (requests per path).
"""

import hashlib
import json
import os
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

SOURCE = Path(os.environ.get("PHA_TEST_LIBRARY", r"C:\tmp\phassets"))

HDRIS = ["kloofendal_misty_morning_puresky", "kloppenheim_01_puresky", "snow_field_2_puresky"]
TEXTURES = ["white_marble", "fine_grained_wood", "beige_wall_002", "blue_metal_plate"]  # beige_wall_002 goes to 32k
MODELS = ["ceramic_vase_01", "WetFloorSign_01"]  # WetFloorSign_01 stops at 4k
ALL = HDRIS + TEXTURES + MODELS
TYPE_DIR = {0: "HDRIs", 1: "Textures", 2: "Models"}


def synth_size(path):
    return 20000 + zlib.crc32(path.encode()) % 60000


def synth_bytes(path):
    seed = hashlib.sha256(path.encode()).digest()
    n = synth_size(path)
    return (seed * (n // 32 + 1))[:n]


class Remote:
    def __init__(self, slugs=ALL):
        self.fail, self.gone, self.slow, self.hits, self.ranges = set(), set(), {}, {}, {}
        self.stall = {}  # path -> bytes sent of a 200 that then goes quiet without closing, until close()
        self.assets, self.files, self.blobs = {}, {}, {}  # blobs: path -> bytes or Path
        self.milestones = None  # the /milestones answer
        self.milestones_delay = 0  # seconds before it is sent
        self.milestones_trickle = 0  # seconds between the bytes of it, when not 0
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.httpd = _Server(("127.0.0.1", 0), _Handler)
        self.httpd.remote = self
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        for slug in slugs:
            self._add(slug)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()

    def source_dir(self, slug):
        for c in [SOURCE / slug] + [SOURCE / d / slug for d in TYPE_DIR.values()]:
            if (c / "info.json").exists():
                return c
        raise FileNotFoundError(slug)

    def _blob(self, key, content):
        """Register content (bytes or a Path) at /dl/<key>; returns (url, size, md5)."""
        data = content.read_bytes() if isinstance(content, Path) else content
        self.blobs["/dl/" + key] = data
        return f"{self.url}/dl/{key}", len(data), hashlib.md5(data).hexdigest()

    def _add(self, slug):
        src = self.source_dir(slug)
        info = json.loads((src / "info.json").read_text())
        files = json.loads(json.dumps(info["files"]))
        t = info["type"]
        if t == 0:
            for res, entry in files["hdri"].items():
                for fmt in [f for f in entry if f != "hdr"]:
                    del entry[fmt]
                hdr = entry["hdr"]
                name = Path(urlparse(hdr["url"]).path).name
                content = src / name if res == "1k" else synth_bytes(f"{slug}/{name}")
                hdr["url"], hdr["size"], hdr["md5"] = self._blob(f"{slug}/{name}", content)
            files = {"hdri": files["hdri"]}
        else:
            for res, entry in files["blend"].items():
                b = entry["blend"]
                content = src / f"{slug}.blend" if res == "1k" else synth_bytes(f"{slug}/{res}.blend")
                b["url"], b["size"], b["md5"] = self._blob(f"{slug}/{res}/{slug}.blend", content)
                for rel, f in b["include"].items():
                    content = src / rel if res == "1k" else synth_bytes(f"{slug}/{rel}")
                    f["url"], f["size"], f["md5"] = self._blob(f"{slug}/{rel}", content)
            files = {"blend": files["blend"]}
        asset = {k: v for k, v in info.items() if k != "files"}
        asset["thumbnail_url"] = self._blob(f"thumb/{slug}.webp", src / "thumbnail.webp")[0].replace("/dl/", "/")
        self.blobs["/" + f"thumb/{slug}.webp"] = self.blobs.pop(f"/dl/thumb/{slug}.webp")
        self.assets[slug] = asset
        self.files[slug] = files

    def bump(self, slug, **changes):
        """The asset changed on the server: new files_hash (and any fields given)."""
        self.assets[slug] = dict(self.assets[slug], files_hash="changed_" + self.assets[slug]["files_hash"], **changes)

    def add_asset(self, slug, from_slug, **fields):
        """A new asset published later: a copy of an existing one under another slug (files are shared)."""
        self.assets[slug] = dict(self.assets[from_slug], name=fields.get("name", slug), date_published=time.time())
        self.files[slug] = self.files[from_slug]

    def path_of(self, slug, rel_or_name):
        """The /dl/ path of a file of an asset (its include key, or the .hdr's name)."""
        return f"/dl/{slug}/{rel_or_name}"

    def make_big(self, slug, rel_or_name, res, nbytes):
        """Replace one file with nbytes of deterministic bytes (and its size and md5 in the file list)."""
        data = (hashlib.sha256(rel_or_name.encode()).digest() * (nbytes // 32 + 1))[:nbytes]
        md5 = hashlib.md5(data).hexdigest()
        self.blobs[self.path_of(slug, rel_or_name)] = data
        files = self.files[slug]
        if "hdri" in files:
            e = files["hdri"][res]["hdr"]
        else:
            e = files["blend"][res]["blend"]["include"][rel_or_name]
        e["size"], e["md5"] = nbytes, md5
        return data

    def count(self, prefix):
        with self.lock:
            return sum(n for p, n in self.hits.items() if p.startswith(prefix))


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, status, body=b"", ctype="application/json", extra=None):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Type", ctype)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _trickle(self, body, pause):
        """A 200 whose body arrives one byte at a time: every read is quick, the whole takes minutes."""
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        for i in range(len(body)):
            self.wfile.write(body[i : i + 1])
            self.wfile.flush()
            if self.server.remote.stop.wait(pause):
                return

    def do_GET(self):
        r = self.server.remote
        path = self.path.split("?")[0]
        with r.lock:
            r.hits[path] = r.hits.get(path, 0) + 1
        if path in r.fail:
            return self._send(500)
        if path in r.gone:
            return self._send(404)
        if path in r.stall:
            body = r.files.get(path[len("/files/"):]) if path.startswith("/files/") else r.blobs.get(path)
            body = json.dumps(body).encode() if isinstance(body, dict) else body
            body = body.read_bytes() if isinstance(body, Path) else (body or b"")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body[: r.stall[path]])
            self.wfile.flush()
            r.stop.wait()
            return
        if path == "/assets":
            return self._send(200, json.dumps(r.assets).encode())
        if path == "/milestones":
            if r.milestones_trickle and r.milestones is not None:
                return self._trickle(json.dumps(r.milestones).encode(), r.milestones_trickle)
            time.sleep(r.milestones_delay)
            return self._send(200, json.dumps(r.milestones).encode()) if r.milestones is not None else self._send(404)
        if path.startswith("/files/"):
            files = r.files.get(path[len("/files/"):])
            return self._send(200, json.dumps(files).encode()) if files else self._send(404)
        data = r.blobs.get(path)
        if data is None:
            return self._send(404)
        if isinstance(data, Path):
            data = data.read_bytes()
        rng = self.headers.get("Range")
        with r.lock:
            r.ranges.setdefault(path, []).append(rng)
        start = 0
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
            if start >= len(data):
                return self._send(416)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(data) - start))
        self.send_header("Content-Type", "application/octet-stream")
        self.end_headers()
        body, sent, step, pause = data[start:], 0, 64 * 1024, r.slow.get(path, 0)
        while sent < len(body):
            if r.stop.is_set():
                return
            self.wfile.write(body[sent : sent + step])
            sent += step
            if pause:
                time.sleep(pause)
