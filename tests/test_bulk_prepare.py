"""utils/sizes_cache.py and utils/bulk_prepare.py (bulk download WP4): the prepare step's size cache and job.

Offline: a local HTTP server on 127.0.0.1 stands in for the API (GET /files/<slug>), and the asset list and real
/files data come from the synthetic full-size library of real info.json files (env PHA_TEST_SIZES, default
E:\\pha_tests\\sizes_bench\\lib, read only). Libraries built here live under E:\\pha_tests\\wp4\\ (PHA_TEST_WORK).
Tests that need the synthetic library SKIP when it is absent. The statusbar/operator side is in
tests/gui_bulk_prepare.py (needs a real window).

Timings of the full-size run are printed as "TIMING ..." lines; the bounds checked here are deliberately generous.
"""

import gzip
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
from fixtures import check, skip  # noqa: E402

BENCH = Path(os.environ.get("PHA_TEST_SIZES", r"E:\pha_tests\sizes_bench\lib"))
WORK = fixtures.WORK / "wp4"
BIG = WORK / "big"  # full copy of the synthetic library, with the asset list; prepare writes its cache here

_state = {}


# --- Data -----------------------------------------------------------------------------------------------------


def bench_list():
    if "list" not in _state:
        _state["list"] = json.loads((BENCH / "asset_list_cache.json").read_text())
    return _state["list"]


def bench_info_path(slug):
    return BENCH / slug / "info.json"


def pick(n_each=4):
    """A mixed handful: n_each HDRIs, textures and models, in a stable order."""
    chosen = []
    for t in (0, 1, 2):
        chosen += [s for s, a in bench_list().items() if a["type"] == t][:n_each]
    return chosen


def assets_for(slugs):
    lst = bench_list()
    return {s: dict(lst[s]) for s in slugs}


_files_cache = {}


def real_files(slug):
    if slug not in _files_cache:
        _files_cache[slug] = json.loads(bench_info_path(slug).read_text())["files"]
    return _files_cache[slug]


# --- The API stand-in -----------------------------------------------------------------------------------------

LOG = []  # slugs requested, in order
PORTS = set()  # client ports seen: how many connections the session opened
BEHAVE = {}  # slug -> "404" | "500" | "garbage" | "empty" | "stall"
OVERRIDE = {}  # slug -> files dict served instead of the real one
DELAY = [0.0]
STOP = threading.Event()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, status, body=b"", ctype="application/json"):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        PORTS.add(self.client_address[1])
        if not path.startswith("/files/"):
            self._send(404)
            return
        slug = path[len("/files/"):]
        LOG.append(slug)
        if DELAY[0]:
            time.sleep(DELAY[0])
        mode = BEHAVE.get(slug)
        if mode == "stall":
            STOP.wait(30)
            return
        if mode == "404":
            self._send(404)
        elif mode == "500":
            self._send(500)
        elif mode == "garbage":
            self._send(200, b"<html>not json")
        elif mode == "empty":
            self._send(200, b"{}")
        else:
            files = OVERRIDE.get(slug) or real_files(slug)
            self._send(200, json.dumps(files).encode())


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


class Server:
    def __enter__(self):
        self.httpd = QuietServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        LOG.clear()
        PORTS.clear()
        BEHAVE.clear()
        OVERRIDE.clear()
        DELAY[0] = 0.0
        STOP.clear()
        return self

    def __exit__(self, *exc):
        STOP.set()
        self.httpd.shutdown()
        self.httpd.server_close()


# --- Libraries ------------------------------------------------------------------------------------------------


def lib(name):
    d = WORK / name
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)  # only ever our own subfolder of wp4
    d.mkdir(parents=True)
    return d


def folder_of(root, slug, layout):
    t = bench_list()[slug]["type"]
    return root / slug if layout == "flat" else root / ("HDRIs", "Textures", "Models")[t] / slug


def make_fetched(root, slugs, layout="flat"):
    """Built assets: just their info.json (what prepare reads), no other files."""
    for s in slugs:
        d = folder_of(root, s, layout)
        d.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(bench_info_path(s), d / "info.json")


def touch_sized(path, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.truncate(size)


def mods():
    fixtures.load_addon()
    return (
        fixtures.addon_module("utils.sizes_cache"),
        fixtures.addon_module("utils.bulk_prepare"),
        fixtures.addon_module("utils.bulk_plan"),
    )


def expected_bytes(slug, res):
    """What the planner should count for one resolution of an asset, from the raw files data."""
    plan = fixtures.addon_module("utils.bulk_plan")
    t = bench_list()[slug]["type"]
    return sum(s.size for s in plan.files_for_res(real_files(slug), t, res))


def no_tmp(root):
    return not list(root.glob("*.tmp"))


# --- Tests ----------------------------------------------------------------------------------------------------


def test_fetched_library_uses_disk_only():
    sc, bp, plan = mods()
    slugs = pick()
    root = lib("fetched")
    make_fetched(root, slugs)
    with Server() as srv:
        res = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        check(res is not None and len(res.entries) == len(slugs), "prepare returns an entry per asset")
        check(len(LOG) == 0 and res.requests == 0, "a fetched library makes zero requests", str(LOG))
        check(set(res.sources.values()) == {bp.SOURCE_INFO}, "sizes came from info.json", str(res.sources))
        check(not res.unknown, "no asset is unknown")
        check(sc.cache_path(root).exists() and no_tmp(root), "the cache was written, no temp file left")
        e0 = res.entries[0]
        check(e0.res_files and "1k" in e0.res_files and e0.files_hash == bench_list()[e0.slug]["files_hash"], "entry has res_files and files_hash")

        # The second run reads the consolidated cache only
        res2 = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        check(set(res2.sources.values()) == {bp.SOURCE_CACHE} and len(LOG) == 0, "second prepare is all cache, zero requests", str(res2.sources))
        # info.json files are no longer read: remove them and it still works
        for s in slugs:
            (folder_of(root, s, "flat") / "info.json").unlink()
        res3 = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        check(res3.sources and set(res3.sources.values()) == {bp.SOURCE_CACHE} and len(LOG) == 0, "a valid cache needs no info.json")


def test_fresh_library_fetches_each_once():
    sc, bp, plan = mods()
    slugs = pick()
    root = lib("fresh")
    with Server() as srv:
        res = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        check(sorted(LOG) == sorted(slugs), "every asset fetched exactly once", f"{len(LOG)} requests")
        check(res.requests == len(slugs) and set(res.sources.values()) == {bp.SOURCE_NETWORK}, "sources are all network")
        check(all(e.res_files for e in res.entries) and not res.unknown, "every entry has sizes")
        check(all(d == {} for d in res.disk.values()), "nothing on disk for any of them")
        # Sizes are right
        slug = slugs[5]
        for r in ("2k", "4k"):
            got = sum(s.size for s in next(e for e in res.entries if e.slug == slug).res_files[r])
            check(got == expected_bytes(slug, r), f"sizes of {slug} {r} match the /files data", f"{got}")
        n = len(LOG)
        res2 = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        check(len(LOG) == n and set(res2.sources.values()) == {bp.SOURCE_CACHE}, "second prepare makes zero requests")
        check(res2.cache_writes == 0, "a second prepare with nothing changed writes nothing")
        check([e.res_files for e in res2.entries] == [e.res_files for e in res.entries] or
              all(set(a.res_files) == set(b.res_files) for a, b in zip(res.entries, res2.entries)), "same entries from the cache")

        # Cache file shape
        data = json.loads(gzip.open(sc.cache_path(root)).read())
        check(data["v"] == 1 and set(data["assets"]) == set(slugs), "cache holds every slug")
        e = data["assets"][slugs[0]]
        check(set(e) == {"h", "t", "r", "d"} and e["h"] == bench_list()[slugs[0]]["files_hash"], "entry has h, t, r, d", str(list(e)))
        check("url" not in json.dumps(e) and "md5" not in json.dumps(e), "no urls or md5s in the cache")


def test_partly_fetched():
    sc, bp, plan = mods()
    slugs = pick()
    fetched, rest = slugs[::2], slugs[1::2]
    root = lib("partly")
    make_fetched(root, fetched)
    with Server() as srv:
        res = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        check(sorted(LOG) == sorted(rest), "only the unfetched assets were requested", f"{sorted(LOG)} vs {sorted(rest)}")
        check(all(res.sources[s] == bp.SOURCE_INFO for s in fetched) and all(res.sources[s] == bp.SOURCE_NETWORK for s in rest), "sources split by fetched state")
        # An info.json whose files_hash is stale is not trusted: the network is used for it
        stale = fetched[0]
        p = folder_of(root, stale, "flat") / "info.json"
        info = json.loads(p.read_text())
        info["files_hash"] = "0" * 40
        p.write_text(json.dumps(info))
        sc_path = sc.cache_path(root)
        sc_path.unlink()
        LOG.clear()
        res = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        check(sorted(LOG) == sorted(rest + [stale]), "a stale info.json is refetched", str(LOG))
        # A locked placeholder (v2) counts as not fetched
        locked = fetched[1]
        (folder_of(root, locked, "flat") / "info.json").write_text(json.dumps({"locked": True, "files_hash": bench_list()[locked]["files_hash"]}))
        sc_path.unlink()
        LOG.clear()
        bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        check(locked in LOG, "a locked placeholder is fetched from the network")


def test_changed_files_hash_invalidates_one():
    sc, bp, plan = mods()
    slugs = pick()
    root = lib("changed")
    with Server() as srv:
        bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        LOG.clear()
        assets = assets_for(slugs)
        target = slugs[6]
        assets[target]["files_hash"] = "f" * 40
        # The new data differs, so a refetch is visible in the sizes
        files = json.loads(json.dumps(real_files(target)))
        for table in files["blend"].values():
            for inc in table["blend"]["include"].values():
                inc["size"] += 1
        OVERRIDE[target] = files
        res = bp.run_prepare(root, assets, api_base=srv.url)
        check(LOG == [target], "only the changed asset was refetched", str(LOG))
        e = next(e for e in res.entries if e.slug == target)
        old = expected_bytes(target, "2k")
        new = sum(s.size for s in e.res_files["2k"])
        check(new > old, "its entry now has the new sizes", f"{old} -> {new}")
        check(e.files_hash == "f" * 40, "its entry carries the new files_hash")
        n = len(LOG)
        bp.run_prepare(root, assets, api_base=srv.url)
        check(len(LOG) == n, "and the new hash is cached")
        # A type change also invalidates
        assets[target]["type"] = 0 if assets[target]["type"] != 0 else 1
        LOG.clear()
        bp.run_prepare(root, assets, api_base=srv.url)
        check(LOG == [target], "a changed type invalidates the entry too")


def test_bad_cache_files_rebuilt():
    sc, bp, plan = mods()
    slugs = pick(3)
    root = lib("badcache")
    with Server() as srv:
        bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        path = sc.cache_path(root)
        good = path.read_bytes()
        cases = {
            "truncated": good[: len(good) // 2],
            "garbage": b"not a gzip file at all",
            "empty file": b"",
            "valid gzip, not json": gzip.compress(b"hello"),
            "json list": gzip.compress(b"[1,2,3]"),
            "wrong version": gzip.compress(json.dumps({"v": 99, "assets": {}}).encode()),
            "assets not a dict": gzip.compress(json.dumps({"v": 1, "assets": []}).encode()),
        }
        for name, blob in cases.items():
            path.write_bytes(blob)
            check(sc.load(root) == {}, f"{name}: loads as empty")
            LOG.clear()
            res = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
            check(sorted(LOG) == sorted(slugs) and not res.unknown, f"{name}: rebuilt from the network", str(len(LOG)))
            check(len(sc.load(root)) == len(slugs) and no_tmp(root), f"{name}: a good cache is back, no temp file")

        # Individual damaged entries are refetched, the rest kept
        cache = sc.load(root)
        cache[slugs[0]]["r"] = {"2k": [["x"]]}  # malformed rows
        cache[slugs[1]] = "nonsense"
        sc.save(root, cache)
        LOG.clear()
        bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        check(sorted(LOG) == sorted(slugs[:2]), "malformed entries are refetched, others kept", str(LOG))

        # An unwritable cache location does not fail the run
        orig = os.replace

        def boom(*a, **k):
            raise OSError("disk full")

        os.replace = boom
        try:
            path.unlink()
            res = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        finally:
            os.replace = orig
        check(res is not None and not res.unknown and res.cache_writes == 0, "a failed cache write does not fail prepare")
        check(not path.exists() and no_tmp(root), "and leaves neither a cache nor a temp file")


def test_cancel_returns_fast_and_keeps_previous_cache():
    sc, bp, plan = mods()
    slugs = pick(8)
    root = lib("cancel")
    with Server() as srv:
        # A previous complete cache for a few assets
        bp.run_prepare(root, assets_for(slugs), api_base=srv.url, limit_slugs=set(slugs[:3]))
        path = sc.cache_path(root)
        before = path.read_bytes()
        LOG.clear()
        DELAY[0] = 0.2  # 21 assets, 16 at a time: ~0.4 s to finish, so cancelling at 0.15 s is mid-way
        state = bp.PrepareState()
        out = {}

        def go():
            out["res"] = bp.run_prepare(root, assets_for(slugs), state=state, api_base=srv.url)
            out["t"] = time.monotonic()

        th = threading.Thread(target=go)
        th.start()
        time.sleep(0.15)
        t0 = time.monotonic()
        state.request_cancel()
        th.join(10)
        dt = out.get("t", time.monotonic() + 99) - t0
        check(out.get("res", 0) is None, "cancelled prepare returns None", repr(out.get("res", "no return")))
        check(dt < 1.0, "cancel returns within 1 s", f"{dt:.2f}s")
        check(path.read_bytes() == before, "the previous cache is byte-identical")
        check(no_tmp(root), "no temp file left")
        check(len(LOG) < len(slugs), "work stopped early", f"{len(LOG)} of {len(slugs) - 3}")

        # Cancel while a request is stalled for ever: still returns at once
        BEHAVE.update({s: "stall" for s in slugs[3:]})
        state = bp.PrepareState()
        out.clear()
        th = threading.Thread(target=go)
        th.start()
        time.sleep(0.4)
        t0 = time.monotonic()
        state.request_cancel()
        th.join(10)
        dt = out.get("t", time.monotonic() + 99) - t0
        check(out.get("res", 0) is None and dt < 1.0, "cancel with every request stalled returns within 1 s", f"{dt:.2f}s")
        check(path.read_bytes() == before and no_tmp(root), "cache still intact")
        STOP.set()  # let the stalled handlers go

        # Cancel during the disk phase (slowed down), after the fetch completed and the cache was saved
        STOP.clear()
        BEHAVE.clear()
        DELAY[0] = 0
        orig = bp.scan_asset

        def slow(*a, **k):
            time.sleep(0.05)
            return orig(*a, **k)

        bp.scan_asset = slow
        try:
            make_fetched(root, slugs)
            state = bp.PrepareState()
            out.clear()
            th = threading.Thread(target=go)
            th.start()
            while state.phase != bp.PHASE_DISK and th.is_alive():
                time.sleep(0.005)
            time.sleep(0.1)
            t0 = time.monotonic()
            state.request_cancel()
            th.join(10)
            dt = out.get("t", time.monotonic() + 99) - t0
            check(out.get("res", 0) is None and dt < 1.0, "cancel during the disk check returns within 1 s", f"{dt:.2f}s")
            cache = sc.load(root)
            check(len(cache) == len(slugs) and no_tmp(root), "the cache on disk is complete and parses")
        finally:
            bp.scan_asset = orig


def test_server_errors_leave_unknown():
    sc, bp, plan = mods()
    slugs = pick()
    root = lib("errors")
    bad = {slugs[0]: "404", slugs[1]: "500", slugs[5]: "garbage", slugs[9]: "empty"}
    bp.RETRY_DELAY = 0  # (the pause between tries has its own test)
    with Server() as srv:
        BEHAVE.update(bad)
        res = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        check(res is not None, "prepare still finishes")
        check(set(res.unknown) == set(bad), "exactly the failing assets are unknown", str(res.unknown))
        check(set(res.errors) == set(bad) and all(res.errors.values()), "each has an error message", str(res.errors))
        good = [e for e in res.entries if e.slug not in bad]
        check(len(good) == len(slugs) - len(bad) and all(e.res_files for e in good), "the rest have sizes")
        check(LOG.count(slugs[1]) == bp.FETCH_TRIES and LOG.count(slugs[0]) == 1, "a 500 is retried, a 404 is not", str(LOG))
        check(set(sc.load(root)) == set(slugs) - set(bad), "failures are not cached")
        # The planner treats unknown entries as unknown
        p = plan.plan_download(res.entries, ["4K"], root)
        check(p.unknown_count == len(bad) and p.bytes > 0, "plan_download counts them as unknown", str(p.unknown_count))
        # Next prepare retries only those
        BEHAVE.clear()
        LOG.clear()
        res = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        check(sorted(LOG) == sorted(bad) and not res.unknown, "a later prepare fetches only the failed ones")

        # Connection refused: nothing listening
        root2 = lib("errors2")
        res = bp.run_prepare(root2, assets_for(slugs[:3]), api_base="http://127.0.0.1:9")
        check(res is not None and len(res.unknown) == 3, "no server at all: all unknown, no exception")


def test_both_layouts_and_plan():
    sc, bp, plan = mods()
    slugs = pick(3)
    chosen = ["2K"]
    for layout in ("flat", "typed"):
        root = lib(f"layout_{layout}")
        make_fetched(root, slugs, layout)
        # A texture's 2k files and an HDRI's 2k file exist in full; one model's 2k file has the wrong size
        tex = next(s for s in slugs if bench_list()[s]["type"] == 1)
        hdri = next(s for s in slugs if bench_list()[s]["type"] == 0)
        model = next(s for s in slugs if bench_list()[s]["type"] == 2)
        for s in (tex, hdri, model):
            t = bench_list()[s]["type"]
            for spec in plan.files_for_res(real_files(s), t, "2k"):
                touch_sized(folder_of(root, s, layout) / spec.rel, spec.size if s != model else spec.size - 1)
        with Server() as srv:
            res = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
            check(len(LOG) == 0 and not res.unknown, f"{layout}: zero requests")
            d = res.disk
            check(d[tex]["2k"].complete and d[tex]["2k"].missing_bytes == 0, f"{layout}: texture 2k complete on disk")
            check(d[tex]["2k"].present_bytes == expected_bytes(tex, "2k"), f"{layout}: present bytes match")
            check(d[hdri]["2k"].complete, f"{layout}: hdri 2k complete")
            check(not d[model]["2k"].complete and d[model]["2k"].missing_bytes > 0, f"{layout}: wrong-size model files are missing")
            check(not d[tex]["4k"].complete and d[tex]["4k"].present_bytes == 0, f"{layout}: 4k not on disk")
            others = [s for s in slugs if s not in (tex, hdri, model)]
            check(all(d[s]["2k"].present_bytes == 0 for s in others), f"{layout}: untouched assets have nothing")
            # The entries are what plan_download needs
            p = plan.plan_download(res.entries, chosen, root)
            want = sum(expected_bytes(s, "2k") for s in slugs) - expected_bytes(tex, "2k") - expected_bytes(hdri, "2k")
            check(p.unknown_count == 0 and p.bytes == want, f"{layout}: plan_download from prepared entries counts the missing bytes", f"{p.bytes} vs {want}")
            # Same from the cache after the info.json files are gone
            res2 = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
            p2 = plan.plan_download(res2.entries, chosen, root)
            check(p2.bytes == want, f"{layout}: and from cached entries")
            # d in the cache follows the disk
            c = sc.load(root)
            check(c[tex]["d"].get("2k") == expected_bytes(tex, "2k"), f"{layout}: cache 'd' records bytes present")
            f4 = plan.files_for_res(real_files(tex), 1, "4k")
            touch_sized(folder_of(root, tex, layout) / f4[0].rel, f4[0].size)
            res3 = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
            check(res3.cache_writes == 1 and sc.load(root)[tex]["d"].get("4k") == f4[0].size, "a disk change is written to the cache", str(res3.cache_writes))

    # A .part file counts as resumable bytes in the disk result
    root = lib("parts")
    make_fetched(root, slugs, "flat")
    tex = next(s for s in slugs if bench_list()[s]["type"] == 1)
    spec = plan.files_for_res(real_files(tex), 1, "4k")[0]
    touch_sized(folder_of(root, tex, "flat") / (spec.rel + ".part"), spec.size // 2)
    with Server() as srv:
        res = bp.run_prepare(root, assets_for(slugs), api_base=srv.url)
        scan = res.disk[tex]["4k"]
        total = expected_bytes(tex, "4k")
        check(scan.missing_bytes == total - spec.size // 2, "a .part counts only for what remains", f"{scan.missing_bytes}")


def test_v2_asset_list_shape():
    fixtures.load_addon()
    gal = fixtures.addon_module("utils.get_asset_list")
    inner = {"a": {"type": 0, "files_hash": "x"}, "b": {"type": 1, "files_hash": "y"}}
    check(gal.unwrap_asset_list({"data": inner}) == inner, "v2 shape {'data': {...}} is unwrapped")
    check(gal.unwrap_asset_list(inner) == inner, "legacy shape is returned as is")
    check(gal.unwrap_asset_list({"data": {"type": 0}}) == {"data": {"type": 0}}, "an asset called 'data' is not unwrapped")
    check(gal.unwrap_asset_list({"data": inner, "x": {}}) == {"data": inner, "x": {}}, "only a lone 'data' key is unwrapped")


def test_state_progress_counts():
    sc, bp, plan = mods()
    slugs = pick()
    root = lib("progress")
    make_fetched(root, slugs[:6])
    with Server() as srv:
        seen = []
        state = bp.PrepareState()
        stop = threading.Event()

        def watch():
            while not stop.is_set():
                seen.append((state.phase, state.done, state.total, state.text))
                time.sleep(0.002)

        DELAY[0] = 0.02
        w = threading.Thread(target=watch)
        w.start()
        res = bp.run_prepare(root, assets_for(slugs), state=state, api_base=srv.url)
        stop.set()
        w.join()
        n_miss = len(slugs)  # no cache: every asset is a miss (info.json or network)
        check(state.total == n_miss + len(slugs) and state.done == state.total, "total is misses + assets and done reaches it", f"{state.done}/{state.total}")
        texts = {t for _, _, _, t in seen}
        check(any(t.startswith("Getting file lists ") and "/" in t for t in texts), "status text counts file lists", str(sorted(texts)[:3]))
        check(any(t.startswith("Checking files on disk ") for t in texts), "status text counts the disk check")
        dones = [d for _, d, _, _ in seen]
        check(dones == sorted(dones), "done never goes backwards")
        check(state.phase == bp.PHASE_DONE, "ends in the done phase")


# --- Full-size library ------------------------------------------------------------------------------------------


def ensure_big():
    """A copy of the synthetic library (info.json files only matter; the placeholder files are copied too) so
    prepare can write its cache next to it. Built once with robocopy."""
    marker = BIG / "asset_list_cache.json"
    if marker.exists():
        return True
    WORK.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["robocopy", str(BENCH), str(BIG), "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/NP", "/MT:16"], capture_output=True)
    return r.returncode < 8 and marker.exists()


def test_full_size_timing_and_pooling():
    if not (BENCH / "asset_list_cache.json").exists():
        skip("full-size timing", f"{BENCH} not found")
        return
    if not ensure_big():
        skip("full-size timing", "could not copy the synthetic library")
        return
    sc, bp, plan = mods()
    assets = assets_for(list(bench_list()))
    n = len(assets)
    cache = sc.cache_path(BIG)
    if cache.exists():
        cache.unlink()

    def timed(label, **kw):
        t = time.monotonic()
        res = bp.run_prepare(BIG, assets, **kw)
        dt = time.monotonic() - t
        print(f"TIMING {label}: {dt:.2f}s, {res.requests} requests, {res.cache_writes} cache writes")
        return res, dt

    with Server() as srv:
        res, dt = timed("fetched library, no cache (info.json + scandir)", api_base=srv.url)
        check(len(LOG) == 0 and len(res.entries) == n and not res.unknown, "full library, fetched: zero requests, all known")
        check(dt < 20, "full library from info.json under 20 s (warm disk)", f"{dt:.1f}s")
        size = cache.stat().st_size
        print(f"TIMING cache file: {size / 1024:.0f} KB gzipped")
        check(100_000 < size < 2_000_000, "cache file is a few hundred KB", str(size))

        res, dt = timed("warm cache (load + validate + scandir)", api_base=srv.url)
        check(len(LOG) == 0 and set(res.sources.values()) == {bp.SOURCE_CACHE}, "full library, cached: all from the cache")
        check(dt < 5, "full library from the cache under 5 s (warm disk)", f"{dt:.1f}s")
        t = time.monotonic()
        loaded = sc.load(BIG)
        ok = sum(1 for s, a in assets.items() if sc.entry_res_files(loaded[s], a["files_hash"], a["type"]))
        dtl = time.monotonic() - t
        print(f"TIMING cache load + validate + convert: {dtl:.2f}s")
        check(ok == n and dtl < 3, "cache load + validate of all assets under 3 s", f"{dtl:.2f}s")

        # Fresh library: every /files over loopback with the pooled session
        root = lib("fresh_big")
        res, dt = timed_fresh(bp, root, assets, srv)
        check(len(LOG) == n and len(set(LOG)) == n, "fresh full library: one request per asset", f"{len(LOG)}")
        check(dt < 60, "fresh full library over loopback under 60 s", f"{dt:.1f}s")
        check(len(PORTS) <= 16, "all requests shared at most 16 keep-alive connections", f"{len(PORTS)} connections")
        # The numbers add up: the plan from the prepared entries
        p = plan.plan_download(res.entries, ["4K"], root)
        check(p.unknown_count == 0 and p.asset_count == n, "plan_download over the full prepared library")
        gib = p.bytes / 1024**3
        print(f"TIMING plan_download of 4K for all unfetched assets: {gib:.1f} GiB")


def timed_fresh(bp, root, assets, srv):
    t = time.monotonic()
    res = bp.run_prepare(root, assets, api_base=srv.url)
    dt = time.monotonic() - t
    print(f"TIMING fresh library over loopback: {dt:.2f}s, {res.requests} requests, {res.cache_writes} cache writes")
    return res, dt


def test_live_opt_in():
    if os.environ.get("PHA_TEST_LIVE") != "1":
        skip("live /files check", "set PHA_TEST_LIVE=1")
        return
    sc, bp, plan = mods()
    slugs = pick(1)
    root = lib("live")
    res = bp.run_prepare(root, assets_for(slugs))  # the real API, three assets
    check(res is not None and not res.unknown and res.requests == len(slugs), "live: three real /files fetched", str(res.errors))


if __name__ == "__main__":
    WORK.mkdir(parents=True, exist_ok=True)
    fixtures.run(
        test_fetched_library_uses_disk_only,
        test_fresh_library_fetches_each_once,
        test_partly_fetched,
        test_changed_files_hash_invalidates_one,
        test_bad_cache_files_rebuilt,
        test_cancel_returns_fast_and_keeps_previous_cache,
        test_server_errors_leave_unknown,
        test_both_layouts_and_plan,
        test_v2_asset_list_shape,
        test_state_progress_counts,
        test_full_size_timing_and_pooling,
        test_live_opt_in,
    )
