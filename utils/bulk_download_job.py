"""The Bulk Download job, as plain code for a background thread: no operator, no dialog, no bpy (the operator
reads what it needs from Blender on the main thread and passes it in; worker threads never touch bpy).

What it does for the selected assets, in the order given:

  plan     bulk_plan.plan_download() against the disk as it is now (so files that arrived since the dialog opened are
           not fetched again), then the assets in waves of WAVE_SIZE:
  lists    each asset's real file list (urls and md5s): from its info.json when it is built and unchanged, else from
           GET /files/{slug}
  download every missing file of the wave through download_many (BULK_DOWNLOAD_THREADS streams, md5-verified, resumable
           .part files): for assets Fetch never built, changed or replaced, the base files first (thumbnail, 1K files,
           the 1K .blend), plus the files of the chosen resolutions for all of them
  build    for those assets, make_blend.py in a background Blender (BULK_BUILD_PROCESSES at a time) marks the asset, and
           info.json is written last, so an asset that was cut off never looks built

One failing asset is recorded and the rest go on. A full disk stops everything with one message, and so does a network that
is gone (NETWORK_DOWN_AFTER files or file lists in a row with no answer at all; the job stays resumable). Cancel (the job's own event
utils/download_stream.py, one for each job: BulkDownloadJob.stop()) stops within ~0.3 s: nothing new starts, running streams stop and keep their .part files, a
running build is killed (its asset has no info.json, so the next run builds it again).

The owner polls progress() and result from its timer; everything here may run on any thread.
"""

import atexit
import json
import logging
import os
import queue
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic

from . import bulk_plan, download_stream, live_jobs
from .asset_paths import library_layout
from .bulk_plan import BASE_RES, Guard, base_files, files_for_res, plan_download

log = logging.getLogger(__name__)

WAVE_SIZE = 16
BULK_BUILD_PROCESSES = 4
LIST_WORKERS = 8
LIST_TIMEOUT = (10, 30)
POLL = 0.05

MAKE_BLEND = Path(__file__).with_name("make_blend.py")
HDRI_TEMPLATE = Path(__file__).with_name("hdri_template.blend")


@dataclass
class JobResult:
    bytes: int = 0  # downloaded and verified this run
    assets_done: int = 0  # assets whose files all arrived (built ones included)
    failed: dict = field(default_factory=dict)  # slug -> first error message
    cancelled: bool = False
    disk_full: str = ""  # the message, when the disk filled up
    network_down: str = ""  # the message, when several files in a row could not reach the server (the job is resumable)
    skipped_unknown: int = 0  # selected assets without a file list, not downloaded
    unsafe: int = 0  # file names refused as unsafe
    total_bytes: int = 0  # what the plan said had to be fetched
    remaining_bytes: int = 0
    error: str = ""  # something unexpected went wrong in the job itself

    @property
    def ok(self):
        return not (self.cancelled or self.disk_full or self.network_down or self.failed or self.error)


def _parallel(items, fn, workers, cancel, on_result):
    """Run fn(item) on up to `workers` daemon threads, calling on_result(item, value) here as each finishes. Returns
    False as soon as cancel is requested (running calls are abandoned and their results dropped), else True. A call that
    raises gives on_result(item, exception)."""
    jobs, results, stop = queue.SimpleQueue(), queue.SimpleQueue(), threading.Event()
    for item in items:
        jobs.put(item)

    def work():
        while not (stop.is_set() or cancel()):
            try:
                item = jobs.get_nowait()
            except queue.Empty:
                return
            try:
                results.put((item, fn(item)))
            except BaseException as e:  # noqa: BLE001 - reported, never lost
                results.put((item, e))

    for i in range(max(1, min(workers, len(items)))):
        threading.Thread(target=work, name=f"pha_bulk_{i}", daemon=True).start()
    try:
        for _ in items:
            while True:
                if cancel():
                    return False
                try:
                    item, value = results.get(timeout=POLL)
                    break
                except queue.Empty:
                    continue
            on_result(item, value)
        return True
    finally:
        stop.set()


def make_blend_args(binary, slug, info, folder, thumbnail_file, files, type):
    """The command line for utils/make_blend.py, exactly as operators/pull_from_polyhaven.py's mark_asset() and
    make_hdr_blend() build it (tests compare the two)."""
    common = [
        slug,
        str(type),
        thumbnail_file,
        ", ".join(info["authors"].keys()),
        ";".join(info["categories"]),
        ";".join(info["tags"]),
    ]
    if type == 0:
        url = files["hdri"][BASE_RES]["hdr"]["url"]
        hdr_file = Path(folder) / Path(url).name
        return [binary, "--background", HDRI_TEMPLATE, "--factory-startup", "--python", MAKE_BLEND, "--",
                *common, "NONE", hdr_file]
    dims = ";".join(str(x) for x in info["dimensions"]) if "dimensions" in info else "NONE"
    return [binary, "--background", Path(folder) / f"{slug}.blend", "--factory-startup", "--python", MAKE_BLEND, "--",
            *common, dims, "NONE"]


BUILD_TIMEOUT = 600  # seconds one asset's background Blender may take before it is killed (normally 2 to 5)
_children = set()  # background Blenders that are running now
_children_lock = threading.Lock()


def _kill(proc):
    try:
        proc.kill()
        proc.wait(5)
    except (OSError, subprocess.TimeoutExpired):
        pass


def terminate_children():
    """Kill every background Blender this module started (on cancel, unregister and at exit). Safe from any thread."""
    with _children_lock:
        procs = list(_children)
    for proc in procs:
        if proc.poll() is None:
            _kill(proc)


atexit.register(terminate_children)  # a quitting Blender must not leave builds running


def run_blender(args, cancel, timeout=None):
    """Run a background Blender and wait for it. Returns its exit code, or None when it was killed because cancel() turned
    true. Raises TimeoutError (after killing it) when it takes longer than `timeout` seconds (BUILD_TIMEOUT).

    Its output goes to a temporary file, never to a pipe or the parent's stdout: a stream nobody reads can fill up and
    block the child for good. The last lines are logged when it fails."""
    timeout = BUILD_TIMEOUT if timeout is None else timeout
    with tempfile.TemporaryFile() as out:
        proc = subprocess.Popen([str(a) for a in args], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
        with _children_lock:
            _children.add(proc)
        try:
            deadline = monotonic() + timeout
            while True:
                try:
                    code = proc.wait(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    if cancel():
                        _kill(proc)
                        return None
                    if monotonic() > deadline:
                        _kill(proc)
                        raise TimeoutError(f"The background Blender did not finish within {timeout:g} s and was stopped")
            out.seek(0)
            text = out.read()[-4000:].decode("utf-8", "replace")
            if code != 0 or "Traceback" in text:
                log.warning(f"Background Blender exited with code {code}:\n{text}")
            return code
        finally:
            with _children_lock:
                _children.discard(proc)
            if proc.poll() is None:
                _kill(proc)


def write_info(folder, info):
    """info.json, replaced atomically (the file that says "this asset is built")."""
    fp = Path(folder) / "info.json"
    tmp = fp.with_name(fp.name + ".tmp")
    tmp.write_text(json.dumps(info, indent=4))
    os.replace(tmp, fp)


class BulkDownloadJob:
    """entries: bulk_plan.Entry per selected asset, in download order. assets: {slug: asset dict from the asset list}
    (names, authors, categories, tags, thumbnail_url, files_hash...). chosen: {"4K", "HIGHEST", ...}. binary: the path of
    Blender's executable (bpy.app.binary_path, read on the main thread). session: http_pool.get_session()."""

    def __init__(self, lib_dir, entries, assets, chosen, binary, session, api_base, cancel=None, threads=None,
                 builds=BULK_BUILD_PROCESSES, wave=WAVE_SIZE, **stream_kwargs):
        self.lib_dir = Path(lib_dir)
        self.entries = list(entries)
        self.assets = assets
        self.chosen = set(chosen)
        self.binary = binary
        self.session = session
        self.api_base = api_base
        self.event = threading.Event()  # this job's own cancel flag: stop() sets it, nothing ever clears it
        user_cancel = cancel
        self.cancel = (lambda: self.event.is_set() or user_cancel()) if user_cancel else self.event.is_set
        self.net = download_stream.NetWatch()
        self.threads = threads or download_stream.BULK_DOWNLOAD_THREADS
        self.builds = builds
        self.wave = wave
        self.stream_kwargs = stream_kwargs  # retries, retry_delay, timeout, chunk_size for download_stream
        self.result = JobResult()
        self.finished = threading.Event()
        self.plan = None
        self.thread = None
        self._lock = threading.Lock()
        self._live = {}  # file key -> bytes of this run received so far
        self._offset = {}  # file key -> bytes already in its .part when the run started (not part of the plan)
        self._done = 0  # bytes of finished files
        self._label = ""
        self._text = "Checking files"
        self._labels = {}  # file key -> "slug 4K"

    # -- Owner API --------------------------------------------------------------------------------------------

    def start(self):
        self.live = live_jobs.spawn("pha_bulk_download", self.event, self._run)
        self.thread = self.live.thread
        return self

    def stop(self):
        """Cancel this job (and only this job). Safe from any thread."""
        self.event.set()

    def alive(self):
        return self.thread is not None and self.thread.is_alive()

    def progress(self):
        """(bytes done, bytes to do, status text) for the status bar."""
        with self._lock:
            done = self._done + sum(self._live.values())
            total = self.result.total_bytes
            text = self._text if not self._label else self._label
        return min(done, total) if total else done, total, text

    # -- The job ----------------------------------------------------------------------------------------------

    def _run(self):
        try:
            self._work()
        except BaseException as e:  # noqa: BLE001 - the owner reports it
            log.exception("Bulk download failed")
            self.result.error = f"[{type(e).__name__}] Bulk download failed: {e}"
        finally:
            r = self.result
            with self._lock:
                r.remaining_bytes = max(0, r.total_bytes - self._done - sum(self._live.values())) if not r.ok else 0
            self.finished.set()

    def _work(self):
        r = self.result
        layout = library_layout(self.lib_dir)
        self._text = "Checking files on disk"
        self.plan = plan_download(self.entries, self.chosen, self.lib_dir, layout, cancel=self.cancel)
        if self._stopped():
            return
        r.total_bytes = self.plan.bytes
        r.skipped_unknown = self.plan.unknown_count
        r.unsafe = self.plan.unsafe_count
        work = [ap for ap in self.plan.assets if not ap.unknown and (ap.files or ap.needs_build)]
        for i in range(0, len(work), self.wave):
            if self._stopped() or r.disk_full or r.network_down:
                return
            self._wave(work[i : i + self.wave])

    def _stopped(self):
        """Has cancel been asked for? Remembers it, so the result says the job was cut short."""
        if self.cancel():
            self.result.cancelled = True
        return self.result.cancelled

    def _fail(self, slug, message):
        with self._lock:
            self.result.failed.setdefault(slug, message)
        log.error(f"Bulk download: {slug}: {message}")

    def _file_list(self, ap):
        """The asset's real /files data. (files, error message)."""
        slug = ap.slug
        if ap.state == "ok" and ap.folder is not None:
            try:
                info = json.loads((ap.folder / "info.json").read_text())
                files = info.get("files")
                if files and bulk_plan.res_keys(files, ap.type):
                    return files, None
            except (OSError, ValueError, AttributeError):
                pass
        url = f"{self.api_base}/files/{slug}"
        message = ""
        no_answer = False
        for _attempt in range(2):
            if self.cancel():
                return None, "cancelled"
            try:
                res = self.session.get(url, timeout=LIST_TIMEOUT)
            except Exception as e:  # noqa: BLE001
                message = f"[{type(e).__name__}] Error retrieving {url}"
                no_answer = True
                continue
            no_answer = False
            self.net.ok()
            if res.status_code >= 500:
                message = f"Error retrieving file list for {slug}, status code: {res.status_code}"
                continue
            if res.status_code != 200:
                return None, f"Error retrieving file list for {slug}, status code: {res.status_code}"
            try:
                files = res.json()
            except ValueError:
                return None, f"File list for {slug} is not valid"
            if not isinstance(files, dict) or not bulk_plan.res_keys(files, ap.type):
                return None, f"File list for {slug} has no usable files"
            return files, None
        if no_answer:
            self.net.fail()
        return None, message

    def _jobs_for(self, ap, files):
        """(base FileJobs, resolution FileJobs) for one asset, from its real file list."""
        folder, slug = ap.folder, ap.slug
        guard = Guard(folder)
        base, more = [], []

        def add(target, spec, label):
            dest = folder / spec.rel
            if not spec.url or not guard.ok(spec.rel, dest.exists()):
                with self._lock:
                    self.result.unsafe += 1
                return
            if target is more:
                try:
                    if dest.stat().st_size == spec.size:
                        return  # already there
                except OSError:
                    pass
            key = (slug, spec.rel)
            job = download_stream.FileJob(spec.url, dest, md5=spec.md5 or None, size=spec.size or None, key=key)
            part = download_stream.part_path(dest)
            download_stream.drop_link(part)  # a link where the .part should be is removed, never followed
            try:
                offset = part.stat().st_size if spec.size and part.stat().st_size < spec.size else 0
            except OSError:
                offset = 0
            with self._lock:
                self._offset[key] = offset
                self._labels[key] = label
            target.append(job)

        if ap.needs_build:
            info = self.assets[slug]
            thumb = info.get("thumbnail_url") or f"https://cdn.polyhaven.com/asset_img/thumbs/{slug}.png?width=256&height=256&format=webp"
            fallback = download_stream.cdn_fallback_url(thumb)
            key = (slug, "thumbnail.webp")
            base.append(download_stream.FileJob(thumb, folder / "thumbnail.webp", key=key,
                                                fallback_urls=(fallback,) if fallback != thumb else ()))
            with self._lock:
                self._offset[key] = 0
                self._labels[key] = f"{slug} 1K"
            for spec in base_files(files, ap.type, slug):
                add(base, spec, f"{slug} 1K")
        for res in ap.keys:
            for spec in files_for_res(files, ap.type, res):
                add(more, spec, f"{slug} {res.upper()}")
        return base, more

    def _on_progress(self, job, done, total):
        with self._lock:
            self._live[job.key] = max(0, done - self._offset.get(job.key, 0))
            self._label = self._labels.get(job.key, "")

    def _on_done(self, job, res):
        with self._lock:
            self._live.pop(job.key, None)
            if res.status == download_stream.OK:
                self._done += max(0, res.bytes - self._offset.get(job.key, 0))
                self.result.bytes += res.bytes

    def _wave(self, wave):
        r = self.result
        by_slug = {ap.slug: ap for ap in wave}
        files_of, errors = {}, {}

        def got(ap, value):
            if isinstance(value, BaseException):
                errors[ap.slug] = f"[{type(value).__name__}] {value}"
            elif value[0] is None:
                errors[ap.slug] = value[1]
            else:
                files_of[ap.slug] = value[0]

        with self._lock:
            self._label = ""
            self._text = f"Getting file lists for {len(wave)} assets"
        if not _parallel(wave, self._file_list, LIST_WORKERS, self.cancel, got):
            self._stopped()
            return
        if self.net.down:  # the file lists did not arrive because the server cannot be reached, not because of the assets
            r.network_down = download_stream.NETWORK_DOWN_MESSAGE
            return
        jobs, base_keys, owner = [], set(), {}
        for ap in wave:
            slug = ap.slug
            if slug not in files_of:
                self._fail(slug, errors.get(slug, "no file list"))
                continue
            if ap.needs_build and not base_files(files_of[slug], ap.type, slug):
                self._fail(slug, "No 1K files to build the asset from")
                continue
            base, more = self._jobs_for(ap, files_of[slug])
            for j in base + more:
                owner[j.key] = slug
                jobs.append(j)
            base_keys.update(j.key for j in base)
        results = {}
        if jobs:
            results = download_stream.download_many(
                jobs, threads=self.threads, cancel=self.cancel, on_file_progress=self._on_progress,
                on_file_done=self._on_done, session=self.session, net=self.net, **self.stream_kwargs,
            )
        with self._lock:
            self._label = ""
        build, finished = [], []
        for ap in wave:
            slug = ap.slug
            if slug in r.failed or slug not in files_of:
                continue
            mine = [(k, v) for k, v in results.items() if owner.get(k) == slug]
            for _key, res in mine:
                if res.status == download_stream.DISK_FULL:
                    r.disk_full = r.disk_full or res.message
                elif res.status == download_stream.NETWORK_DOWN:
                    r.network_down = r.network_down or res.message
                elif res.status == download_stream.FAILED and not (res.network and self.net.down):
                    self._fail(slug, res.message)  # (a file that only failed to connect before the batch gave up is not the asset's fault)
            if ap.needs_build:
                if all(v.success for k, v in mine if k in base_keys):
                    build.append(ap)  # resolution files that failed are already recorded; the base is still worth building
            elif all(v.success for _k, v in mine):
                finished.append(ap)
        if r.disk_full or r.network_down or self._stopped():
            return
        built = set()

        def build_one(ap):
            return self._build(ap, files_of[ap.slug])

        def built_one(ap, value):
            if isinstance(value, BaseException):
                self._fail(ap.slug, f"[{type(value).__name__}] {value}")
            elif value:
                self._fail(ap.slug, value)
            else:
                built.add(ap.slug)

        if build:
            with self._lock:
                self._text = f"Building {len(build)} assets"
            if not _parallel(build, build_one, self.builds, self.cancel, built_one):
                self._stopped()
                return
        finished += [ap for ap in build if ap.slug in built and ap.slug not in r.failed]
        r.assets_done += len({ap.slug for ap in finished})

    def _build(self, ap, files):
        """Mark the asset in a background Blender and write info.json. None, or an error message."""
        slug, folder = ap.slug, ap.folder
        info = dict(self.assets[slug])
        info["files"] = files
        thumb = folder / "thumbnail.webp"
        with self._lock:
            self._label = f"Building {slug}"
        args = make_blend_args(self.binary, slug, info, folder, thumb, files, ap.type)
        code = run_blender(args, self.cancel)
        if code is None:
            return "cancelled"
        if code != 0:
            log.warning(f"Building {slug}: Blender exited with code {code}")
        if self.cancel():
            return "cancelled"
        write_info(folder, info)
        return None
