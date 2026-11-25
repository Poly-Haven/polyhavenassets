"""The prepare step of Bulk Download, as plain code for a background thread. No dialog, no operator, no bpy.context.

run_prepare() works out, for every asset in the list, its file sizes per resolution and what is already on disk:

  1. Sizes come from, in order: the sizes cache (valid while its files_hash matches the list's), the asset's own
     info.json (when it is built and its files_hash matches: no network), then GET /files/{slug} over one pooled
     keep-alive session with a bounded number of workers. An asset whose request fails is left "unknown" (no
     res_files) and never fails the rest. Failures are not cached, so the next prepare retries them.
  2. New or changed sizes are merged into the cache file (atomic replace), but only once the whole fetch finished:
     a cancelled run writes nothing, so the previous cache stays exactly as it was.
  3. One scandir pass per built asset gives the bytes present and missing per resolution.

Nothing in here touches bpy (workers included): the owner reads whatever it needs from Blender on the main thread
and passes it in (session, library path, flags), and copies cancel/progress between this and Blender's properties.

Progress and cancel go through a PrepareState: the thread updates phase/done/total/text, the owner (the operator's
timer) reads them and calls request_cancel(). Cancel is polled every 50 ms and run_prepare returns None at once;
requests already in flight finish on their own (the pool is not waited for) and their results are dropped.
"""

import json
import logging
import os
import queue
import threading
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic

from . import sizes_cache
from .asset_paths import find_asset_dir
from .bulk_plan import Entry, asset_state, normalize_files, scan_asset

log = logging.getLogger(__name__)

API_BASE = "https://api.polyhaven.com"
FETCH_WORKERS = 16
RETRY_DELAY = 1.0  # seconds before another try of a /files request that was refused or failed
RETRY_AFTER_CAP = 30.0  # the longest wait a Retry-After header may ask for
FETCH_TRIES = 3
DISK_WORKERS = 8
TIMEOUT = (10, 30)
POLL = 0.05  # seconds between cancel checks while waiting for workers

PHASE_START = "start"
PHASE_FILES = "files"  # getting file lists
PHASE_DISK = "disk"  # checking files on disk
PHASE_DONE = "done"

SOURCE_CACHE = "cache"
SOURCE_INFO = "info"
SOURCE_NETWORK = "network"


class PrepareState:
    """Shared between the worker thread (writes) and its owner (reads, and request_cancel())."""

    def __init__(self):
        self.phase = PHASE_START
        self.done = 0  # steps finished across both phases
        self.total = 0  # steps in the whole run; 0 until known
        self.text = "Preparing"
        self.requests = 0  # /files requests made
        self._cancel = threading.Event()  # this job's own flag: nothing clears it
        self._lock = threading.Lock()

    @property
    def event(self):
        return self._cancel

    def request_cancel(self):
        self._cancel.set()

    @property
    def cancelled(self):
        return self._cancel.is_set()

    def count_request(self):
        with self._lock:
            self.requests += 1


@dataclass
class DiskRes:
    """What is on disk for one resolution of one asset."""

    present_bytes: int = 0
    missing_bytes: int = 0
    complete: bool = False
    files: int = 0  # Bulk Delete: how many files a delete of this resolution removes (.part leftovers included)


@dataclass
class PrepareResult:
    entries: list = field(default_factory=list)  # bulk_plan.Entry in list order; res_files None = size unknown
    disk: dict = field(default_factory=dict)  # slug -> {res key: DiskRes}; {} for assets not built
    sources: dict = field(default_factory=dict)  # slug -> SOURCE_*, only for assets with sizes
    errors: dict = field(default_factory=dict)  # slug -> message, for assets left unknown
    needs_build: dict = field(default_factory=dict)  # slug -> True for built assets that are changed, locked or unreadable
    assets: dict = field(default_factory=dict)  # {slug: asset dict} of the list used (set by the operator, for the dialog)
    requests: int = 0
    cache_writes: int = 0
    seconds: float = 0.0

    @property
    def unknown(self):
        return [e.slug for e in self.entries if not e.res_files]


# --- Sizes ----------------------------------------------------------------------------------------------------


def _from_info(folder, files_hash, type, slug):
    """res_files from the built asset's info.json when its files_hash matches, else None. Never raises."""
    if folder is None or not files_hash:
        return None
    try:
        with open(folder / "info.json", "r") as f:
            info = json.load(f)
        if info.get("locked") or info.get("files_hash") != files_hash:
            return None
        return normalize_files(info["files"], type, slug) or None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _retry_wait(res, attempt):
    """Seconds to wait before another try: the server's Retry-After (whole seconds) when it sent one, else a short step that
    grows with the attempt, never more than RETRY_AFTER_CAP."""
    after = None
    try:
        after = float(res.headers.get("Retry-After")) if res is not None else None
    except (TypeError, ValueError, AttributeError):
        after = None
    wait = after if after is not None and after >= 0 else RETRY_DELAY * (attempt + 1)
    return min(RETRY_AFTER_CAP, wait)


def _from_network(session, base, slug, type, state):
    """(res_files, None) or (None, message). A connection error, a 429 or a 5xx is tried again after a pause (the server's
    Retry-After, up to RETRY_AFTER_CAP), FETCH_TRIES times in all; the pause ends at once on cancel."""
    url = f"{base}/files/{slug}"
    message = ""
    last = None  # the previous attempt's response, for its Retry-After
    for attempt in range(FETCH_TRIES):
        if state.cancelled:
            return None, "cancelled"
        if attempt and state.event.wait(_retry_wait(last, attempt - 1)):
            return None, "cancelled"
        state.count_request()
        last = None
        try:
            res = last = session.get(url, timeout=TIMEOUT)
        except Exception as e:
            message = f"[{type_name(e)}] Error retrieving {url}"
            continue
        if res.status_code == 429 or res.status_code >= 500:
            message = f"Error retrieving file list for {slug}, status code: {res.status_code}"
            continue
        if res.status_code != 200:
            return None, f"Error retrieving file list for {slug}, status code: {res.status_code}"
        try:
            res_files = normalize_files(res.json(), type, slug)
        except (ValueError, AttributeError, TypeError):
            return None, f"File list for {slug} is not valid"
        return (res_files, None) if res_files else (None, f"File list for {slug} has no usable files")
    return None, message


def type_name(e):
    return type(e).__name__


# --- Worker pool ----------------------------------------------------------------------------------------------


def _pool(state, items, fn, workers, on_result, text):
    """Run fn(item) for every item on up to `workers` daemon threads, calling on_result(item, result) here as each
    finishes. Returns False as soon as cancel is requested. Workers only look at the cancel event, never at bpy, and
    stop taking work once it is set (or once this function returns for any reason), so nothing queued outlives a
    cancel and daemon threads cannot hold Blender open at exit. Results come back through a queue, so each completion
    costs O(1) however many items there are."""
    jobs = queue.SimpleQueue()
    results = queue.SimpleQueue()
    stop = threading.Event()
    for item in items:
        jobs.put(item)

    def work():
        while not (stop.is_set() or state.cancelled):
            try:
                item = jobs.get_nowait()
            except queue.Empty:
                return
            try:
                results.put((item, fn(item), None))
            except BaseException as e:  # fn failing must not stall the loop below
                results.put((item, None, e))

    total = len(items)
    for i in range(min(workers, total)):
        threading.Thread(target=work, name=f"pha_prepare_{i}", daemon=True).start()
    try:
        finished = 0
        while finished < total:
            if state.cancelled:
                return False
            try:
                item, out, error = results.get(timeout=POLL)
            except queue.Empty:
                continue
            if error is not None:
                raise error
            on_result(item, out)
            finished += 1
            state.done += 1
            state.text = f"{text} {finished}/{total}"
        return not state.cancelled
    finally:
        stop.set()


def fetch_asset_list(session, lib_dir, early_access=False, api_base=None):
    """GET /assets?t=all through the session and cache it as <lib>/asset_list_cache.json (the file Fetch uses).
    (error, None) or (None, {slug: asset})."""
    url = f"{api_base or API_BASE}/assets?t=all" + ("&future=true" if early_access else "")
    try:
        res = session.get(url, timeout=TIMEOUT)
    except Exception as e:
        return f"[{type_name(e)}] Error retrieving {url}", None
    if res.status_code != 200:
        return f"Error retrieving asset list, status code: {res.status_code}", None
    try:
        data = res.json()
    except ValueError:
        return "The asset list is not valid JSON", None
    if not isinstance(data, dict) or not data:
        return "The asset list is empty", None
    path = Path(lib_dir) / "asset_list_cache.json"
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(data))
        os.replace(tmp, path)
    except OSError as e:
        log.warning(f"Could not cache the asset list: {e}")
        try:
            tmp.unlink()
        except OSError:
            pass
    return None, data


# --- The job --------------------------------------------------------------------------------------------------


def run_prepare(lib_dir, assets, state=None, session=None, api_base=None, limit_slugs=None):
    """Prepare every asset of `assets` ({slug: asset dict from the asset list}) for the library at lib_dir.

    Returns a PrepareResult, or None when cancelled (the cache is not touched after that point). limit_slugs
    restricts the run to those slugs (for tests); the rest of the cache is kept as it is. session defaults to
    utils.http_pool's shared session.
    """
    t0 = monotonic()
    state = state or PrepareState()
    lib_dir = Path(lib_dir)
    api_base = api_base or API_BASE  # read at call time, so a test can point the whole module at a local server
    slugs = [s for s in assets if limit_slugs is None or s in limit_slugs]
    result = PrepareResult()
    cache = sizes_cache.load(lib_dir)
    new_entries = {}  # slug -> entry, fetched or rebuilt this run
    res_by_slug = {}

    # Cache validation: a dict lookup and a string compare per asset
    misses = []
    for slug in slugs:
        a = assets[slug]
        res_files = None
        if slug in cache:
            res_files = sizes_cache.entry_res_files(cache[slug], a.get("files_hash"), a.get("type"))
        if res_files:
            res_by_slug[slug] = res_files
            result.sources[slug] = SOURCE_CACHE
        else:
            misses.append(slug)
    state.total = len(misses) + len(slugs)

    # Sizes: info.json on disk first, then the network
    if misses:
        state.phase = PHASE_FILES
        state.text = f"Getting file lists 0/{len(misses)}"
        if session is None:
            from . import http_pool  # imports bpy: the owner should pass a session made on the main thread

            session = http_pool.get_session()

        def resolve(slug):
            if state.cancelled:
                return None, None, "cancelled"
            a = assets[slug]
            folder = find_asset_dir(lib_dir, slug, a.get("type"))
            res_files = _from_info(folder, a.get("files_hash"), a.get("type"), slug)
            if res_files:
                return res_files, SOURCE_INFO, None
            res_files, error = _from_network(session, api_base, slug, a.get("type"), state)
            return res_files, (SOURCE_NETWORK if res_files else None), error

        def got(slug, out):
            res_files, source, error = out
            if res_files:
                res_by_slug[slug] = res_files
                result.sources[slug] = source
                a = assets[slug]
                new_entries[slug] = sizes_cache.make_entry(a.get("files_hash"), a.get("type"), res_files)
            else:
                result.errors[slug] = error or "unknown error"
                log.warning(f"No file sizes for {slug}: {error}")

        if not _pool(state, misses, resolve, FETCH_WORKERS, got, "Getting file lists"):
            return None
        # The fetch is complete, so this is the one point it can be saved safely
        if new_entries and _save(lib_dir, assets, cache, new_entries, limit_slugs):
            result.cache_writes += 1

    # Disk check
    state.phase = PHASE_DISK
    state.text = f"Checking files on disk 0/{len(slugs)}"

    def check_disk(slug):
        if state.cancelled:
            return None
        a = assets[slug]
        folder = find_asset_dir(lib_dir, slug, a.get("type"))
        res_files = res_by_slug.get(slug)
        if folder is None or not res_files:
            return {}, False
        disk = {
            res: DiskRes(s.present_bytes, s.missing_bytes, s.complete)
            for res, s in scan_asset(folder, res_files).items()
        }
        return disk, asset_state(folder, a.get("files_hash")) != "ok"

    def disk_done(slug, out):
        disk, rebuild = out if out else ({}, False)
        result.disk[slug] = disk
        if rebuild:
            result.needs_build[slug] = True

    if not _pool(state, slugs, check_disk, DISK_WORKERS, disk_done, "Checking files on disk"):
        return None

    # Keep the cache's "d" current, only when something changed
    changed = {}
    for slug, disk in result.disk.items():
        entry = new_entries.get(slug) or cache.get(slug)
        if slug not in res_by_slug or entry is None:
            continue
        present = {res: d.present_bytes for res, d in disk.items()}
        if entry.get("d") != present:
            changed[slug] = {**entry, "d": present}
    if changed and not state.cancelled and _save(lib_dir, assets, cache, {**new_entries, **changed}, limit_slugs):
        result.cache_writes += 1

    for slug in slugs:
        a = assets[slug]
        result.entries.append(
            Entry(slug, a.get("type"), res_by_slug.get(slug), a.get("files_hash"), result.needs_build.get(slug, False))
        )
    result.requests = state.requests
    result.seconds = monotonic() - t0
    state.phase = PHASE_DONE
    return result


def _save(lib_dir, assets, cache, updates, limit_slugs):
    """Merge updates into the existing cache, drop slugs no longer in the list (a limited run keeps the rest), write
    it atomically. False, with a warning, if it could not be written: the run goes on without a cache."""
    merged = {s: e for s, e in cache.items() if s in assets or limit_slugs is not None}
    merged.update(updates)
    try:
        sizes_cache.save(lib_dir, merged)
        return True
    except OSError as e:
        log.warning(f"Could not write the sizes cache: {e}")
        return False
