r"""Fetch and Revalidate against a server that answers 200, sends part of the body and goes quiet without closing (#154).
Headless, offline: tests/bulk_remote.py stands in for the API and for both image hosts (cdn.polyhaven.com is one local
server, cdn.polyhaven.org another). The timeouts are patched down to half a second so each case takes about a second.
"""

import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import bulk_remote as br  # noqa: E402
import fixtures  # noqa: E402
import requests  # noqa: E402
from fixtures import check  # noqa: E402

WORK = fixtures.WORK / "stall"
HOSTS = {}
M = {}
SHORT = (0.5, 0.5)


def setup():
    M["dl"] = fixtures.addon_module("utils.download_file")
    M["pull"] = fixtures.addon_module("operators.pull_from_polyhaven")
    M["pull"].make_hdr_blend = lambda *a, **k: None  # the background Blender that builds the .blend is not under test
    M["dl"].REQ_TIMEOUT = M["pull"].REQ_TIMEOUT = SHORT
    M["dl"].NET_RETRY_PAUSE = 0.2
    real_get = requests.get

    def get(url, *a, **k):
        for host, key in (
            ("https://api.polyhaven.com", "a"), ("https://cdn.polyhaven.com", "a"), ("https://cdn.polyhaven.org", "b")
        ):
            if url.startswith(host):
                url = HOSTS[key].url + url[len(host):]
        return real_get(url, *a, **k)

    requests.get = get
    M["real_get"] = real_get


def start(slugs=br.HDRIS[:2], copies=0):
    """Two servers; every asset's thumbnail is on the primary CDN host. Returns the list of slugs."""
    for key in "ab":
        HOSTS[key] = br.Remote(slugs=br.HDRIS[:2])
    a, b = HOSTS["a"], HOSTS["b"]
    for i in range(copies):
        a.add_asset(f"copy_{i:02d}", br.HDRIS[0])
        a.blobs[f"/thumb/copy_{i:02d}.webp"] = a.blobs[f"/thumb/{br.HDRIS[0]}.webp"]
    for slug in a.assets:
        a.assets[slug]["thumbnail_url"] = f"https://cdn.polyhaven.com/thumb/{slug}.webp"
    b.blobs.update({k: v for k, v in a.blobs.items() if k.startswith("/thumb/")})
    bpy.context.window_manager.pha_props.progress_cancel = False
    lib = WORK / "lib"
    shutil.rmtree(lib, ignore_errors=True)
    lib.mkdir(parents=True)
    return lib, list(a.assets)


def stop():
    bpy.context.window_manager.pha_props.progress_cancel = False
    for r in HOSTS.values():
        r.close()
    HOSTS.clear()


def update(lib, slug):
    return M["pull"].update_asset(bpy.context, slug, HOSTS["a"].assets[slug], lib, False)


def thumb(slug):
    return f"/thumb/{slug}.webp"


def test_stalled_thumbnail_falls_back_to_org():
    lib, slugs = start()
    try:
        slug = slugs[0]
        HOSTS["a"].stall[thumb(slug)] = 10
        t = time.monotonic()
        error, result = update(lib, slug)
        took = time.monotonic() - t
        check(error is None and result == slug, "a thumbnail stalled on .com is fetched from .org", f"{error} {result}")
        check(HOSTS["a"].hits[thumb(slug)] == 2, "the stalled host got the first try and one retry", str(HOSTS["a"].hits))
        check(HOSTS["b"].hits.get(thumb(slug)) == 1, "the fallback host was asked once", str(HOSTS["b"].hits))
        check(took < 6, "bounded", f"{took:.1f} s")
    finally:
        stop()


def test_thumbnail_stalled_on_both_is_an_error():
    lib, slugs = start()
    try:
        slug = slugs[0]
        HOSTS["a"].stall[thumb(slug)] = 10
        HOSTS["b"].stall[thumb(slug)] = 0
        t = time.monotonic()
        error, result = update(lib, slug)
        took = time.monotonic() - t
        check(result is None and error and "Error retrieving" in error, "the error is reported", f"{error} {result}")
        check(HOSTS["b"].hits[thumb(slug)] == 2, "the fallback host also got a retry", str(HOSTS["b"].hits))
        check(took < 8, "bounded", f"{took:.1f} s")
    finally:
        stop()


def test_stalled_file_list_and_file_do_not_stop_the_rest():
    lib, slugs = start(copies=2)
    try:
        bad_list, bad_file, ok1, ok2 = slugs[0], slugs[1], slugs[2], slugs[3]
        HOSTS["a"].stall[f"/files/{bad_list}"] = 5
        hdr = br.HDRIS[1]
        name = HOSTS["a"].files[hdr]["hdri"]["1k"]["hdr"]["url"][len(HOSTS["a"].url):]
        HOSTS["a"].stall[name] = 100
        # the copies reuse the first asset's files, so only the second asset's download is stalled
        t = time.monotonic()
        with ThreadPoolExecutor(max_workers=1) as ex:  # one worker: it must be released by each stall
            out = list(ex.map(lambda s: update(lib, s), [bad_list, bad_file, ok1, ok2]))
        took = time.monotonic() - t
        errors = [e for e, _ in out if e]
        check(out[0][0] and "files/" in out[0][0], "the stalled file list is an error", str(out[0]))
        check(out[1][0] and "Error retrieving" in out[1][0], "the stalled file is an error", str(out[1]))
        check(len(errors) == 2 and out[2][1] == ok1 and out[3][1] == ok2, "the others went on", str(out))
        check(took < 12, "bounded", f"{took:.1f} s")
    finally:
        stop()


def test_every_worker_stalled_at_once():
    lib, slugs = start(copies=18)
    try:
        for s in slugs:
            HOSTS["a"].stall[f"/files/{s}"] = 5
        t = time.monotonic()
        with ThreadPoolExecutor(max_workers=20) as ex:
            out = list(ex.map(lambda s: update(lib, s), slugs))
        took = time.monotonic() - t
        check(len(out) == 20 and all(e and r is None for e, r in out), "all 20 end in an error", str(out[:2]))
        check(took < 5, "the fetch ends within the bound", f"{took:.1f} s")
    finally:
        stop()


def test_cancel_during_a_stalled_request_returns_promptly():
    lib, slugs = start()
    real = M["dl"].REQ_TIMEOUT
    M["dl"].REQ_TIMEOUT = (30, 30)  # the real size: only the cancel can end this in time
    try:
        slug = slugs[0]
        HOSTS["a"].stall[thumb(slug)] = 10
        threading.Timer(0.5, lambda: setattr(bpy.context.window_manager.pha_props, "progress_cancel", True)).start()
        t = time.monotonic()
        msg = M["dl"].download_file(f"https://cdn.polyhaven.com{thumb(slug)}", lib / "t.webp")
        took = time.monotonic() - t
        check(msg and msg.startswith("Cancelled"), "cancelled", str(msg))
        check(took < 3, "returns promptly", f"{took:.1f} s")
    finally:
        M["dl"].REQ_TIMEOUT = real
        stop()


def main():
    fixtures._check_work_dir()
    WORK.mkdir(parents=True, exist_ok=True)
    fixtures.load_addon()
    setup()
    fixtures.run(
        test_stalled_thumbnail_falls_back_to_org,
        test_thumbnail_stalled_on_both_is_an_error,
        test_stalled_file_list_and_file_do_not_stop_the_rest,
        test_every_worker_stalled_at_once,
        test_cancel_during_a_stalled_request_returns_promptly,
    )


if __name__ == "__main__":
    main()
