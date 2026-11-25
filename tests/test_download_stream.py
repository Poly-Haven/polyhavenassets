"""utils/download_stream.py and utils/http_pool.py (bulk download WP2), against a local HTTP server on 127.0.0.1.

The server can serve files (with Range), stall before or during the body, drop the connection mid-file, send wrong
bytes and return errors, so everything runs offline. One opt-in test (env PHA_TEST_LIVE=1) fetches a real 1K jpg
from the live service. Downloaded files go under E:\\pha_tests\\wp2\\ (PHA_TEST_WORK).
"""

import hashlib
import shutil
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
from fixtures import check  # noqa: E402

WORK = fixtures.WORK / "wp2"
BLOCK = 1024 * 1024
STOP = threading.Event()  # releases handlers that are stalling on purpose


def block(i):
    return hashlib.sha256(str(i).encode()).digest() * (BLOCK // 32)


def generated_md5(blocks):
    h = hashlib.md5()
    for i in range(blocks):
        h.update(block(i))
    return h.hexdigest()


def md5_of(data):
    return hashlib.md5(data).hexdigest()


SMALL = hashlib.sha256(b"small").digest() * 20000  # 640 KB
SMALL_MD5 = md5_of(SMALL)
MID = hashlib.sha256(b"mid").digest() * 200000  # 6.4 MB
MID_MD5 = md5_of(MID)
LOG = []  # (path, Range header, User-Agent)
DROPPED = set()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, status, body_len, extra=None):
        self.send_response(status)
        self.send_header("Content-Length", str(body_len))
        self.send_header("Content-Type", "application/octet-stream")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _serve(self, data, honour_range=True, cut=None, slow=0.0):
        rng = self.headers.get("Range")
        start = 0
        if rng and honour_range:
            start = int(rng.split("=")[1].split("-")[0])
            if start >= len(data):
                self._send(416, 0)
                return
            self._send(206, len(data) - start, {"Content-Range": f"bytes {start}-{len(data) - 1}/{len(data)}"})
        else:
            self._send(200, len(data))
        body = data[start:]
        sent = 0
        step = 64 * 1024
        while sent < len(body):
            if cut is not None and sent >= cut:
                self.close_connection = True
                self.connection.close()
                return
            self.wfile.write(body[sent : sent + step])
            sent += step
            if slow:
                time.sleep(slow)

    def do_GET(self):
        path = self.path.split("?")[0]
        LOG.append((path, self.headers.get("Range"), self.headers.get("User-Agent")))
        if path == "/small":
            self._serve(SMALL)
        elif path == "/mid":
            self._serve(MID)
        elif path == "/slow":  # ~6.4 MB at ~3 MB/s: long enough to cancel in the middle
            self._serve(MID, slow=0.02)
        elif path == "/norange":
            self._serve(MID, honour_range=False, slow=0.01)
        elif path == "/drop":  # cuts the connection halfway, the first time only
            if path not in DROPPED:
                DROPPED.add(path)
                self._serve(MID, cut=len(MID) // 2)
            else:
                self._serve(MID)
        elif path == "/wrong":  # right length, wrong bytes
            self._serve(bytes(len(SMALL)))
        elif path == "/short":  # promises more than it sends
            self._serve(SMALL, cut=len(SMALL) // 2)
        elif path == "/stall_body":  # 128 KB, then nothing
            self._send(200, len(MID))
            self.wfile.write(MID[:128 * 1024])
            self.wfile.flush()
            STOP.wait(30)
        elif path == "/stall_headers":
            STOP.wait(30)
        elif path == "/500":
            self._send(500, 0)
        elif path == "/404":
            self._send(404, 0)
        elif path == "/big":
            n = int(self.headers.get("X-Blocks", "200"))
            self._send(200, n * BLOCK)
            for i in range(n):
                self.wfile.write(block(i))
        else:
            self._send(404, 0)


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # clients abort on purpose (cancel, drop tests)


class Server:
    def __enter__(self):
        self.httpd = QuietServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        LOG.clear()
        DROPPED.clear()
        STOP.clear()
        return self

    def __exit__(self, *exc):
        STOP.set()
        self.httpd.shutdown()
        self.httpd.server_close()


def workdir(name):
    d = WORK / name
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)  # only ever our own subfolder of wp2
    d.mkdir(parents=True)
    return d


def stream():
    fixtures.load_addon()
    return fixtures.addon_module("utils.download_stream")


def hits(path):
    return [entry for entry in LOG if entry[0] == path]


def test_small_file_and_headers():
    ds = stream()
    pool = fixtures.addon_module("utils.http_pool")
    d = workdir("small")
    with Server() as srv:
        res = ds.download_stream(srv.url + "/small", d / "a.jpg", md5=SMALL_MD5, size=len(SMALL), retry_delay=0)
        check(res.status == ds.OK and res.success, "small file downloads", repr(res))
        check((d / "a.jpg").read_bytes() == SMALL, "final file has the right bytes")
        check(not (d / "a.jpg.part").exists(), "no .part left after success")
        check(res.bytes == len(SMALL), "Result.bytes is the file size")
        ua = hits("/small")[0][2]
        check(ua.startswith("Blender: PH Assets/"), "request carries the add-on's User-Agent", str(ua))

        n = len(LOG)
        res = ds.download_stream(srv.url + "/small", d / "a.jpg", md5=SMALL_MD5, retry_delay=0)
        check(res.status == ds.SKIPPED and len(LOG) == n, "a matching existing file is skipped with no request", repr(res))

        # The shared session is one object with a keep-alive pool
        s1, s2 = pool.get_session(), pool.get_session()
        check(s1 is s2, "http_pool returns one shared session")
        check(s1.get_adapter("https://x").poolmanager.connection_pool_kw.get("maxsize") == 16, "pool size is 16")
        check(s1.headers["User-Agent"].startswith("Blender: PH Assets/"), "session uses REQ_HEADERS")
        check("gzip" in s1.headers.get("Accept-Encoding", ""), "session accepts gzip for API calls")
        check(s1.headers.get("Connection", "").lower() == "keep-alive", "session asks for keep-alive")
        pool.close_session()
        check(pool.get_session() is not s1, "close_session makes the next call a fresh session")


def test_keepalive_reuse():
    """Sequential API-style requests reuse one TCP connection."""
    stream()
    pool = fixtures.addon_module("utils.http_pool")
    with Server() as srv:
        ports = set()
        orig = Handler.do_GET

        def spy(self):
            ports.add(self.client_address[1])
            orig(self)

        Handler.do_GET = spy
        try:
            for _ in range(10):
                pool.get(srv.url + "/small").content
        finally:
            Handler.do_GET = orig
        check(len(ports) == 1, "ten requests used one connection", str(ports))


def test_resume_and_cancel_leaves_part():
    ds = stream()
    d = workdir("cancel")
    dest = d / "big.exr"
    with Server() as srv:
        flag = threading.Event()

        def progress(done, total):
            if done >= 256 * 1024:
                flag.set()

        res = ds.download_stream(
            srv.url + "/slow", dest, md5=MID_MD5, size=len(MID), cancel=flag.is_set, progress=progress,
            chunk_size=64 * 1024, retry_delay=0,
        )
        part = ds.part_path(dest)
        check(res.status == ds.CANCELLED, "cancel returns CANCELLED", repr(res))
        check(part.exists() and 0 < part.stat().st_size < len(MID), "cancel leaves a partial .part", str(part.exists()))
        check(not dest.exists(), "no final file after cancel")
        kept = part.stat().st_size

        res = ds.download_stream(srv.url + "/mid", dest, md5=MID_MD5, size=len(MID), retry_delay=0)
        check(res.status == ds.OK, "rerun completes", repr(res))
        resumed = [h for h in hits("/mid") if h[1]]
        check(resumed and resumed[0][1] == f"bytes={kept}-", "rerun sent Range from the .part size", str(hits("/mid")))
        check(dest.read_bytes() == MID and not part.exists(), "resumed file is byte-identical, .part gone")


def test_resume_with_no_expected_md5_or_size():
    ds = stream()
    d = workdir("resume_nohash")
    dest = d / "x.bin"
    with Server() as srv:
        ds.part_path(dest).write_bytes(MID[:1000])
        res = ds.download_stream(srv.url + "/mid", dest, retry_delay=0)
        check(res.status == ds.OK and dest.read_bytes() == MID, "resume works without md5/size", repr(res))


def test_server_ignores_range_restarts():
    ds = stream()
    d = workdir("norange")
    dest = d / "x.bin"
    with Server() as srv:
        ds.part_path(dest).write_bytes(MID[:100000])
        res = ds.download_stream(srv.url + "/norange", dest, md5=MID_MD5, size=len(MID), retry_delay=0)
        check(res.status == ds.OK, "a 200 to a Range request restarts and completes", repr(res))
        check(hits("/norange")[0][1] == "bytes=100000-", "the Range header was sent")
        check(dest.read_bytes() == MID, "restarted file is correct (no stale prefix kept)")


def test_stale_part_with_wrong_prefix():
    """A .part that is not a prefix of the file (file changed) fails the md5, is discarded and the retry is clean."""
    ds = stream()
    d = workdir("stale")
    dest = d / "x.bin"
    with Server() as srv:
        ds.part_path(dest).write_bytes(b"garbage" * 1000)
        res = ds.download_stream(srv.url + "/mid", dest, md5=MID_MD5, size=len(MID), retry_delay=0)
        check(res.status == ds.OK and dest.read_bytes() == MID, "garbage .part is discarded and the file completes", repr(res))
        check(len(hits("/mid")) == 2 and hits("/mid")[1][1] is None, "second attempt started from zero", str(hits("/mid")))


def test_oversized_part_and_complete_part():
    ds = stream()
    d = workdir("sizes")
    with Server() as srv:
        dest = d / "over.bin"
        ds.part_path(dest).write_bytes(SMALL + b"extra")
        res = ds.download_stream(srv.url + "/small", dest, md5=SMALL_MD5, size=len(SMALL), retry_delay=0)
        check(res.status == ds.OK and dest.read_bytes() == SMALL, "a .part longer than the file restarts", repr(res))

        dest = d / "full.bin"
        ds.part_path(dest).write_bytes(SMALL)
        n = len(LOG)
        res = ds.download_stream(srv.url + "/small", dest, md5=SMALL_MD5, size=len(SMALL), retry_delay=0)
        check(res.status == ds.OK and dest.read_bytes() == SMALL and len(LOG) == n, "a complete .part is verified and renamed without a request", repr(res))


def test_md5_mismatch():
    ds = stream()
    d = workdir("md5")
    dest = d / "bad.jpg"
    with Server() as srv:
        res = ds.download_stream(srv.url + "/wrong", dest, md5=SMALL_MD5, size=len(SMALL), retries=2, retry_delay=0)
        check(res.status == ds.FAILED and "md5" in res.message, "md5 mismatch fails", repr(res))
        check(len(hits("/wrong")) == 3, "it retried twice before failing", str(len(hits("/wrong"))))
        check(not dest.exists(), "no final file after md5 failure")
        check(not ds.part_path(dest).exists(), "no corrupt .part kept after md5 failure")
        check(all(h[1] is None for h in hits("/wrong")), "retries after a mismatch do not resume the corrupt data")

        # An existing final file with the wrong md5 is replaced only by a verified one
        dest2 = d / "old.jpg"
        dest2.write_bytes(b"old")
        res = ds.download_stream(srv.url + "/small", dest2, md5=SMALL_MD5, retry_delay=0)
        check(res.status == ds.OK and dest2.read_bytes() == SMALL, "a wrong existing file is replaced by a verified download", repr(res))
        dest3 = d / "keep.jpg"
        dest3.write_bytes(b"old")
        res = ds.download_stream(srv.url + "/wrong", dest3, md5=SMALL_MD5, retries=0)
        check(res.status == ds.FAILED, "failed replacement fails")


def test_connection_drop_resumes():
    ds = stream()
    d = workdir("drop")
    dest = d / "x.bin"
    with Server() as srv:
        res = ds.download_stream(srv.url + "/drop", dest, md5=MID_MD5, size=len(MID), retry_delay=0)
        check(res.status == ds.OK, "a dropped connection is retried and completes", repr(res))
        h = hits("/drop")
        check(len(h) == 2 and h[1][1] and h[1][1].startswith("bytes="), "the retry resumed with Range", str(h))
        check(dest.read_bytes() == MID, "file correct after a drop")

        dest2 = d / "short.bin"
        res = ds.download_stream(srv.url + "/short", dest2, md5=SMALL_MD5, retries=1, retry_delay=0)
        check(res.status == ds.FAILED and not dest2.exists(), "a body shorter than Content-Length never becomes the final file", repr(res))


def test_http_errors_and_fallback():
    ds = stream()
    d = workdir("errors")
    with Server() as srv:
        res = ds.download_stream(srv.url + "/404", d / "a", retries=1, retry_delay=0)
        check(res.status == ds.FAILED and "404" in res.message, "404 fails with the status in the message", repr(res))
        res = ds.download_stream(srv.url + "/500", d / "b", retries=2, retry_delay=0)
        check(res.status == ds.FAILED and len(hits("/500")) == 3, "500 is retried then fails", repr(res))
        check(not (d / "a").exists() and not (d / "b").exists(), "no files for errors")

        res = ds.download_stream(srv.url + "/404", d / "c", md5=SMALL_MD5, retries=0, fallback_urls=[srv.url + "/small"])
        check(res.status == ds.OK and (d / "c").read_bytes() == SMALL, "fallback URL is used when the primary fails", repr(res))
        check(ds.cdn_fallback_url("https://cdn.polyhaven.com/asset_img/thumbs/x.png?w=1") == "https://cdn.polyhaven.org/asset_img/thumbs/x.png?w=1", "cdn fallback host swap")

        # Connection refused (nothing listening)
        res = ds.download_stream("http://127.0.0.1:9/x", d / "e", retries=1, retry_delay=0, timeout=(1, 1))
        check(res.status == ds.FAILED, "connection refused fails cleanly", repr(res))

        # The destination folder cannot be created (a file is in the way): a failed Result, not an exception
        (d / "blocker").write_bytes(b"x")
        res = ds.download_stream(srv.url + "/small", d / "blocker" / "f", retries=0)
        check(res.status == ds.FAILED, "unwritable destination fails without raising", repr(res))


def test_timeout():
    ds = stream()
    d = workdir("timeout")
    with Server() as srv:
        t = time.monotonic()
        res = ds.download_stream(srv.url + "/stall_headers", d / "a", retries=1, retry_delay=0, timeout=(2, 0.5))
        dt = time.monotonic() - t
        check(res.status == ds.FAILED and 0.9 < dt < 4, "stalled headers time out and fail", f"{res!r} {dt:.1f}s")

        t = time.monotonic()
        dest = d / "b"
        res = ds.download_stream(srv.url + "/stall_body", dest, retries=1, retry_delay=0, timeout=(2, 0.5), chunk_size=16 * 1024)
        dt = time.monotonic() - t
        check(res.status == ds.FAILED and dt < 6, "a body that stalls times out and fails", f"{res!r} {dt:.1f}s")
        check(not dest.exists(), "no final file after a timeout")
        check(len(hits("/stall_body")) == 2, "the stalled body was retried", str(len(hits("/stall_body"))))


def test_cancel_is_prompt():
    ds = stream()
    d = workdir("prompt")
    with Server() as srv:
        for path, what in (("/stall_headers", "before headers"), ("/stall_body", "during the body")):
            flag = threading.Event()
            out = {}

            def go(path=path, flag=flag, out=out):
                out["res"] = ds.download_stream(srv.url + path, d / path.strip("/"), cancel=flag.is_set, retry_delay=0, chunk_size=16 * 1024)
                out["t"] = time.monotonic()

            th = threading.Thread(target=go)
            th.start()
            time.sleep(1.0)
            t0 = time.monotonic()
            flag.set()
            th.join(10)
            dt = out.get("t", time.monotonic() + 99) - t0
            check(out.get("res") is not None and out["res"].status == ds.CANCELLED, f"cancel {what} returns CANCELLED", repr(out.get("res")))
            check(dt < 1.0, f"cancel {what} returns within 1 s", f"{dt:.2f}s")

        # Cancel during the retry wait
        flag = threading.Event()
        threading.Timer(0.5, flag.set).start()
        t0 = time.monotonic()
        res = ds.download_stream(srv.url + "/500", d / "w", cancel=flag.is_set, retries=3, retry_delay=30)
        check(res.status == ds.CANCELLED and time.monotonic() - t0 < 2, "cancel interrupts the retry wait", repr(res))

        # Already cancelled: no request at all
        n = len(LOG)
        res = ds.download_stream(srv.url + "/small", d / "never", cancel=lambda: True)
        check(res.status == ds.CANCELLED and len(LOG) == n, "cancelled before starting makes no request")


def test_streaming_memory_flat():
    ds = stream()
    d = workdir("memory")
    dest = d / "big.exr"
    blocks = 200
    expected = generated_md5(blocks)
    import ctypes
    from ctypes import wintypes

    if sys.platform != "win32":
        fixtures.skip("test_streaming_memory_flat", "needs the Windows working-set API")
        return

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")
        ]

    k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]

    def working_set():
        pmc = PMC()
        pmc.cb = ctypes.sizeof(pmc)
        psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        return pmc.WorkingSetSize

    peak = [working_set()]
    base = peak[0]
    running = threading.Event()
    running.set()

    def sample():
        while running.is_set():
            peak[0] = max(peak[0], working_set())
            time.sleep(0.02)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    with Server() as srv:
        t = time.monotonic()
        res = ds.download_stream(srv.url + "/big", dest, md5=expected, size=blocks * BLOCK, retry_delay=0)
        dt = time.monotonic() - t
    running.clear()
    sampler.join()
    growth = (peak[0] - base) / 1e6
    check(res.status == ds.OK, "200 MB generated file downloads and verifies", repr(res))
    check(dest.exists() and dest.stat().st_size == blocks * BLOCK, "200 MB file is on disk at its final name")
    check(growth < 60, f"memory stays flat while streaming 200 MB (grew {growth:.0f} MB, {dt:.1f}s)", f"grew {growth:.0f} MB")


def test_download_many_isolation_and_bounds():
    ds = stream()
    d = workdir("many")
    with Server() as srv:
        jobs = [
            ds.FileJob(srv.url + "/small", d / "ok1.bin", md5=SMALL_MD5, size=len(SMALL), key="ok1"),
            ds.FileJob(srv.url + "/404", d / "missing.bin", key="missing"),
            ds.FileJob(srv.url + "/wrong", d / "wrong.bin", md5=SMALL_MD5, key="wrong"),
            ds.FileJob(srv.url + "/mid", d / "ok2.bin", md5=MID_MD5, size=len(MID), key="ok2"),
            ds.FileJob(srv.url + "/drop", d / "drop.bin", md5=MID_MD5, key="drop"),
            ds.FileJob(srv.url + "/small", d / "sub" / "ok3.bin", md5=SMALL_MD5, key="ok3"),
        ]
        done = []
        res = ds.download_many(jobs, threads=3, retries=1, retry_delay=0, on_file_done=lambda j, r: done.append(j.key))
        status = {k: r.status for k, r in res.items()}
        check(status == {"ok1": ds.OK, "missing": ds.FAILED, "wrong": ds.FAILED, "ok2": ds.OK, "drop": ds.OK, "ok3": ds.OK}, "one failed file does not stop the others", str(status))
        check(sorted(done) == sorted(res), "on_file_done fired once per job")
        check(not (d / "missing.bin").exists() and not (d / "wrong.bin").exists(), "failed files left no final file")
        check((d / "sub" / "ok3.bin").exists(), "sub-folders are created")

    # Bounded concurrency: never more than `threads` requests in flight
    with Server() as srv:
        active, peak, lock = [0], [0], threading.Lock()
        orig = Handler.do_GET

        def counting(self):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            try:
                orig(self)
            finally:
                with lock:
                    active[0] -= 1

        Handler.do_GET = counting
        try:
            jobs = [ds.FileJob(srv.url + "/slow", d / f"c{i}.bin", md5=MID_MD5, key=i) for i in range(8)]
            res = ds.download_many(jobs, threads=3, retry_delay=0)
        finally:
            Handler.do_GET = orig
        check(all(r.status == ds.OK for r in res.values()), "8 downloads on 3 threads all complete", str({k: r.status for k, r in res.items()}))
        check(peak[0] <= 3, f"at most 3 in flight (peak {peak[0]})")
        check(peak[0] >= 2, "and they do overlap", str(peak[0]))


def test_download_many_cancel():
    ds = stream()
    d = workdir("many_cancel")
    with Server() as srv:
        flag = threading.Event()
        jobs = [ds.FileJob(srv.url + "/slow", d / f"c{i}.bin", md5=MID_MD5, key=i) for i in range(10)]
        started = threading.Event()
        out = {}

        def prog(job, done, total):
            if done > 100000:
                started.set()

        def go():
            out["res"] = ds.download_many(jobs, threads=2, cancel=flag.is_set, on_file_progress=prog, retry_delay=0, chunk_size=64 * 1024)
            out["t"] = time.monotonic()

        th = threading.Thread(target=go)
        th.start()
        check(started.wait(10), "downloads started")
        t0 = time.monotonic()
        flag.set()
        th.join(10)
        dt = out.get("t", t0 + 99) - t0
        res = out["res"]
        check(dt < 1.0, f"the whole job stops within 1 s of cancel ({dt:.2f}s)")
        statuses = [r.status for r in res.values()]
        check(len(res) == 10 and all(s == ds.CANCELLED for s in statuses), "every job reports CANCELLED", str(statuses))
        check(not list(d.glob("*.bin")), "no final files after cancel")
        check(len(list(d.glob("*.part"))) <= 2, "only the in-flight files left a .part")
        check(len(hits("/slow")) <= 2, "no new requests after cancel", str(len(hits("/slow"))))


def test_progress_callback():
    ds = stream()
    d = workdir("progress")
    with Server() as srv:
        seen = []
        res = ds.download_stream(srv.url + "/mid", d / "p.bin", md5=MID_MD5, size=len(MID), progress=lambda done, total: seen.append((done, total)), chunk_size=1024 * 1024)
        check(res.status == ds.OK and seen[-1] == (len(MID), len(MID)), "progress ends at (size, size)", str(seen[-1:]))
        check(all(a[0] <= b[0] for a, b in zip(seen, seen[1:])), "progress never goes backwards on a clean download")


def test_live_service():
    if not __import__("os").environ.get("PHA_TEST_LIVE"):
        fixtures.skip("test_live_service", "set PHA_TEST_LIVE=1 to download one real 1K jpg")
        return
    ds = stream()
    pool = fixtures.addon_module("utils.http_pool")
    d = workdir("live")
    files = pool.get_json("https://api.polyhaven.com/files/rocky_terrain_02")
    entry = files["Diffuse"]["1k"]["jpg"]
    res = ds.download_stream(entry["url"], d / "rocky_terrain_02_diff_1k.jpg", md5=entry["md5"], size=entry["size"])
    check(res.status == ds.OK, "live: a real 1K jpg downloads and its md5 matches", repr(res))
    check((d / "rocky_terrain_02_diff_1k.jpg").stat().st_size == entry["size"], "live: size matches /files")
    res = ds.download_stream(entry["url"], d / "rocky_terrain_02_diff_1k.jpg", md5=entry["md5"], size=entry["size"])
    check(res.status == ds.SKIPPED, "live: a second run skips")


if __name__ == "__main__":
    fixtures.run(
        test_small_file_and_headers,
        test_keepalive_reuse,
        test_resume_and_cancel_leaves_part,
        test_resume_with_no_expected_md5_or_size,
        test_server_ignores_range_restarts,
        test_stale_part_with_wrong_prefix,
        test_oversized_part_and_complete_part,
        test_md5_mismatch,
        test_connection_drop_resumes,
        test_http_errors_and_fallback,
        test_timeout,
        test_cancel_is_prompt,
        test_streaming_memory_flat,
        test_download_many_isolation_and_bounds,
        test_download_many_cancel,
        test_progress_callback,
        test_live_service,
    )
