"""Streaming, resumable, md5-verified file downloader for the bulk features (Fetch keeps using download_file).

Bytes go straight to `<dest>.part` in chunks (memory stays flat for files of any size) and the file is renamed to
its final name only once its md5 (and size, when known) match, so a final name never holds a truncated or corrupt
file. An existing `.part` is resumed with a Range request; a server that answers 200 instead restarts it. Cancelling
(or a crash) leaves the `.part` for the next run. One failed file never raises: it comes back as a failed Result.
"""

import atexit
import errno
import logging
import os
import queue
import threading
from hashlib import md5 as _md5
from pathlib import Path
from time import monotonic, sleep

from . import http_pool
from .filehash import filehash

log = logging.getLogger(__name__)

CHUNK_SIZE = 1024 * 1024
TIMEOUT = (10, 60)  # (connect, read) seconds. Read is per socket read, so a stalled transfer fails after 60 s
RETRIES = 3
RETRY_DELAY = 5
BULK_DOWNLOAD_THREADS = 4

OK = "ok"
SKIPPED = "skipped"  # the final file was already there and matched
CANCELLED = "cancelled"
FAILED = "failed"
DISK_FULL = "disk_full"  # out of space: the whole batch stops, no further requests are made

_CANCEL_POLL = 0.1


class Cancelled(Exception):
    pass


class Result:
    """Outcome of one file. status is OK, SKIPPED, CANCELLED or FAILED; message explains a failure."""

    __slots__ = ("status", "message", "bytes", "dest")

    def __init__(self, status, message="", nbytes=0, dest=None):
        self.status, self.message, self.bytes, self.dest = status, message, nbytes, dest

    @property
    def success(self):
        return self.status in (OK, SKIPPED)

    def __repr__(self):
        return f"Result({self.status!r}, {self.message!r}, bytes={self.bytes})"


class FileJob:
    """One file to fetch. md5 and size are optional but should be given for asset files."""

    def __init__(self, url, dest, md5=None, size=None, key=None, fallback_urls=()):
        self.url, self.dest, self.md5, self.size = url, Path(dest), md5, size
        self.key = key if key is not None else url
        self.fallback_urls = tuple(fallback_urls)


def part_path(dest):
    dest = Path(dest)
    return dest.with_name(dest.name + ".part")


def cdn_fallback_url(url):
    """cdn.polyhaven.com falls back to the Cloudflare-proxied mirror cdn.polyhaven.org (as Fetch does for thumbnails)."""
    return url.replace("://cdn.polyhaven.com/", "://cdn.polyhaven.org/", 1)


# Worker threads must never touch bpy (reading bpy.context from a thread crashes Blender while it quits). They only
# look at this Event. The main thread sets it: pump_cancel() from the operator's timer copies the add-on's cancel
# property into it, and cancel_all() (called by unregister and at interpreter exit) sets it unconditionally.
_cancel_event = threading.Event()


def cancel_all():
    """Stop every running and queued download. Safe from any thread; call it from the add-on's unregister()."""
    _cancel_event.set()


def reset_cancel():
    """Clear the cancel flag before a new job (download_many does it itself when it uses the default cancel)."""
    _cancel_event.clear()


def pump_cancel():
    """MAIN THREAD ONLY (call it from the operator's modal timer): copy pha_props.progress_cancel into the event.
    Returns True when cancel is requested. If the property group is gone (add-on disabled) it cancels everything."""
    try:
        import bpy

        if bpy.context.window_manager.pha_props.progress_cancel:
            cancel_all()
    except Exception:
        cancel_all()
    return _cancel_event.is_set()


def default_cancel():
    """The shared cancel flag. Touches no Blender data, so it is safe on any thread."""
    return _cancel_event.is_set()


atexit.register(cancel_all)  # a quitting Blender must not wait for queued files


def _sleep_cancellable(seconds, cancel):
    end = monotonic() + seconds
    while monotonic() < end:
        if cancel():
            raise Cancelled()
        sleep(min(_CANCEL_POLL, max(0.0, end - monotonic())))


class _Reader:
    """Runs the request and the body reads on a helper thread and hands the results over a small queue, so the
    caller can stop waiting within ~0.1 s of a cancel. (Closing or shutting down a socket from another thread does
    not wake a blocked read on Windows, so a stalled read is abandoned instead: the helper dies by itself when the
    read timeout fires and closes its response then.) The queue holds at most a few chunks, so memory stays flat."""

    def __init__(self, session, url, headers, timeout, chunk_size):
        self.stop = threading.Event()
        self.queue = queue.Queue(maxsize=4)
        self._args = (session, url, headers, timeout, chunk_size)
        threading.Thread(target=self._run, daemon=True).start()

    def _put(self, item):
        while not self.stop.is_set():
            try:
                self.queue.put(item, timeout=_CANCEL_POLL)
                return True
            except queue.Full:
                pass
        return False

    def _run(self):
        session, url, headers, timeout, chunk_size = self._args
        response = None
        try:
            response = session.get(url, headers=headers, stream=True, timeout=timeout)
            if not self._put(("headers", response)):
                return
            for chunk in response.iter_content(chunk_size):
                if self.stop.is_set() or not self._put(("data", chunk)):
                    return
            self._put(("end", None))
        except BaseException as e:  # noqa: BLE001 - handed to the caller
            self._put(("error", e))
        finally:
            if response is not None:
                response.close()

    def next(self, cancel):
        """The next (kind, value), waiting in 0.1 s steps so cancel() is honoured. Raises Cancelled."""
        while True:
            try:
                return self.queue.get(timeout=_CANCEL_POLL)
            except queue.Empty:
                if cancel():
                    self.stop.set()
                    raise Cancelled()

    def close(self):
        self.stop.set()


class _Retry(Exception):
    """An attempt failed in a way worth retrying (network error, 5xx, short body)."""


class _Mismatch(_Retry):
    """The md5 of a complete download was wrong. Retried once at most."""


class _GiveUp(_Retry):
    """Not transient (404, 403, 410): do not retry this URL (the next fallback URL is still tried)."""


_open = open  # a seam so tests can simulate a full disk
_GIVE_UP_STATUS = (403, 404, 410)


def _disk_full(e):
    return isinstance(e, OSError) and (e.errno == errno.ENOSPC or getattr(e, "winerror", None) in (39, 112))


def _hash_file(path, hasher, chunk_size, cancel):
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk_size), b""):
            hasher.update(block)
            if cancel():
                raise Cancelled()


def _attempt(session, url, part, expected_md5, expected_size, cancel, progress, timeout, chunk_size):
    """One try. Returns the final size on success; raises Cancelled or _Retry."""
    have = part.stat().st_size if part.exists() else 0
    if expected_size is not None and have > expected_size:
        part.unlink()  # longer than the file can be, so not a prefix of it
        have = 0

    if have and not expected_md5:
        part.unlink()  # without an md5 a leftover cannot be trusted: start from zero
        have = 0

    hasher = _md5()
    reader = None
    try:
        if have and expected_size is not None and have == expected_size:
            # A complete download that was never renamed: just verify it
            _hash_file(part, hasher, chunk_size, cancel)
            written = have
        else:
            headers = {"Accept-Encoding": "identity"}  # raw bytes: offsets and md5 must match the server's file
            if have:
                headers["Range"] = f"bytes={have}-"
            reader = _Reader(session, url, headers, timeout, chunk_size)
            kind, response = reader.next(cancel)
            if kind == "error":
                raise _Retry(f"{type(response).__name__} requesting the file") from response

            status = response.status_code
            mode = "wb"
            if status == 206 and have:
                crange = response.headers.get("Content-Range", "")
                if not crange.startswith(f"bytes {have}-"):
                    part.unlink()
                    raise _Retry(f"unexpected Content-Range {crange!r}, restarting")
                mode = "ab"
            elif status == 200:
                have = 0  # the server ignored Range (or none was sent): the whole file again
            elif status == 416 and have:
                part.unlink()  # our offset was rejected (file changed): start over
                raise _Retry("resume rejected (416), restarting")
            elif status in _GIVE_UP_STATUS:
                raise _GiveUp(f"status code {status}")
            else:
                raise _Retry(f"status code {status}")

            total = expected_size
            length = response.headers.get("Content-Length")
            if length is not None and length.isdigit():
                total = have + int(length)
                if expected_size is not None and total != expected_size:
                    raise _Retry(f"server reports {total} bytes, expected {expected_size}")

            if mode == "ab":
                _hash_file(part, hasher, chunk_size, cancel)  # so the md5 covers the whole file
            written = have
            if progress:
                progress(written, total)
            with _open(part, mode) as f:
                while True:
                    kind, chunk = reader.next(cancel)
                    if kind == "end":
                        break
                    if kind == "error":
                        raise _Retry(f"{type(chunk).__name__} while reading the file") from chunk
                    if cancel():
                        raise Cancelled()
                    if not chunk:
                        continue
                    f.write(chunk)
                    hasher.update(chunk)
                    written += len(chunk)
                    if progress:
                        progress(written, total)
            if total is not None and written != total:
                raise _Retry(f"incomplete: got {written} of {total} bytes")

        if expected_md5 and hasher.hexdigest().lower() != expected_md5.lower():
            part.unlink(missing_ok=True)  # corrupt (or from a changed file): never resume from it
            raise _Mismatch(f"md5 mismatch (expected {expected_md5.lower()}, got {hasher.hexdigest()})")
        if expected_size is not None and written != expected_size:
            part.unlink(missing_ok=True)
            raise _Retry(f"size {written} does not match the expected {expected_size}")
        return written
    finally:
        if reader is not None:
            reader.close()


def download_stream(
    url,
    dest,
    md5=None,
    size=None,
    cancel=None,
    progress=None,
    session=None,
    retries=RETRIES,
    retry_delay=RETRY_DELAY,
    timeout=TIMEOUT,
    chunk_size=CHUNK_SIZE,
    fallback_urls=(),
):
    """Download `url` to `dest` and return a Result (never raises for download problems).

    md5/size: expected values; with md5 the final file is only created when it matches. If `dest` already exists and
    matches (md5, else size) it is left alone and the Result is SKIPPED.
    cancel: callable returning True to stop (default: the statusbar cancel flag). Honoured within ~0.1 s even
    when the server stalls; the `.part` is kept.
    progress(bytes_done, total_or_None): called after each chunk. bytes_done can fall back to 0 when a file restarts.
    retries: extra attempts per URL after the first, `retry_delay` seconds apart. fallback_urls are tried in order
    after the primary URL has used its attempts (e.g. [cdn_fallback_url(url)]).
    """
    dest = Path(dest)
    cancel = cancel or default_cancel
    part = part_path(dest)

    try:
        if dest.exists():
            if md5:
                if filehash(dest).lower() == md5.lower():
                    log.info(f"Skipping {dest.name}, already downloaded")
                    return Result(SKIPPED, nbytes=dest.stat().st_size, dest=dest)
            elif size is not None and dest.stat().st_size == size:
                return Result(SKIPPED, nbytes=size, dest=dest)
        if cancel():
            return Result(CANCELLED, f"Cancelled {dest.name}", dest=dest)

        dest.parent.mkdir(parents=True, exist_ok=True)
        session = session or http_pool.get_session()
        last = ""
        mismatches = 0
        for u in (url, *fallback_urls):
            for attempt in range(retries + 1):
                try:
                    if attempt:
                        _sleep_cancellable(retry_delay, cancel)
                        log.warning(f"Retrying {dest.name} ({attempt}/{retries}): {last}")
                    nbytes = _attempt(session, u, part, md5, size, cancel, progress, timeout, chunk_size)
                    os.replace(part, dest)
                    return Result(OK, nbytes=nbytes, dest=dest)
                except Cancelled:
                    return Result(CANCELLED, f"Cancelled {dest.name} mid-download", dest=dest)
                except _Mismatch as e:
                    last = str(e)
                    mismatches += 1
                    if mismatches >= 2:  # bad metadata or a bad mirror: more full downloads will not help
                        msg = f"Error downloading {dest.name}: {last}, twice. The file on the server does not match its listed md5."
                        log.error(msg)
                        return Result(FAILED, msg, dest=dest)
                except _GiveUp as e:
                    last = str(e)
                    break
                except _Retry as e:
                    last = str(e)
        msg = f"Error downloading {dest.name}: {last}"
        log.error(msg)
        return Result(FAILED, msg, dest=dest)
    except Exception as e:  # disk full, permission denied, a vanished folder...
        if cancel():
            return Result(CANCELLED, f"Cancelled {dest.name}", dest=dest)
        if _disk_full(e):
            msg = f"Out of disk space while downloading {dest.name}. Free some space and run the download again."
            log.error(msg)
            return Result(DISK_FULL, msg, dest=dest)
        msg = f"Error downloading {dest.name}: [{type(e).__name__}] {e}"
        log.error(msg)
        return Result(FAILED, msg, dest=dest)


def download_many(jobs, threads=BULK_DOWNLOAD_THREADS, cancel=None, on_file_progress=None, on_file_done=None, session=None, **kwargs):
    """Download FileJobs on `threads` daemon streams. Returns {job.key: Result} for every job.

    One failing file does not stop the others, except a full disk (DISK_FULL), which stops the batch: the files
    not yet done come back DISK_FULL with the same message and make no requests. After cancel, jobs not yet started
    come back CANCELLED and running ones stop within ~0.1 s, leaving their `.part`. Workers are daemon threads fed
    from a plain queue and are never joined, so quitting Blender mid-job does not wait for them.
    on_file_progress(job, bytes_done, total) and on_file_done(job, result) are called from the worker threads.
    Extra kwargs go to download_stream (retries, retry_delay, timeout, chunk_size).

    cancel=None uses the shared event (see cancel_all / pump_cancel) and clears it first. Call this from a
    daemon thread (not the main thread) and call http_pool.refresh_verify() on the main thread beforehand.
    """
    if cancel is None:
        reset_cancel()
        cancel = default_cancel
    session = session or http_pool.get_session()
    jobs = list(jobs)
    todo = queue.Queue()
    for job in jobs:
        todo.put(job)
    done = queue.Queue()
    full = {}  # filled with the message once the disk is full

    def run(job):
        if full:
            return Result(DISK_FULL, full["msg"], dest=job.dest)
        if cancel():
            return Result(CANCELLED, f"Cancelled {job.dest.name}", dest=job.dest)
        res = download_stream(
            job.url,
            job.dest,
            md5=job.md5,
            size=job.size,
            cancel=cancel,
            session=session,
            fallback_urls=job.fallback_urls,
            progress=(lambda d, total, j=job: on_file_progress(j, d, total)) if on_file_progress else None,
            **kwargs,
        )
        if res.status == DISK_FULL:
            full.setdefault("msg", res.message)
        return res

    def worker():
        while True:
            try:
                job = todo.get_nowait()
            except queue.Empty:
                return
            try:
                res = run(job)
            except BaseException as e:  # noqa: BLE001 - one bad job must not lose the rest
                res = Result(FAILED, f"[{type(e).__name__}] {e}", dest=job.dest)
            if on_file_done:
                try:
                    on_file_done(job, res)
                except Exception:
                    log.exception("on_file_done failed")
            done.put((job, res))

    for _ in range(max(1, min(threads, len(jobs)))):
        threading.Thread(target=worker, daemon=True).start()

    results = {}
    for _ in jobs:
        job, res = done.get()
        results[job.key] = res
    return results
