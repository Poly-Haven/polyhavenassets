"""The remembered Bulk Download job: <library>/.pha_bulk_job.json. Pure Python (no bpy, no network).

It holds what the last bulk download was (resolutions, filters, sort, selection) so the dialog can open with it applied
and the same download can be run again now and then to keep the library complete. Per library, because the selection only
makes sense for that library. The file is replaced atomically (temp file in the same folder, then os.replace), so a crash
leaves either the old complete file or the new one. A missing, corrupt, truncated or newer-format file reads as "no job";
an older or partly wrong one is read as far as it makes sense and the rest falls back to defaults.

    {"version": 1, "saved_at": ..., "finished_at": ..., "state": "running" | "interrupted" | "completed",
     "resolutions": ["4K", "8K"], "filters": {"type", "catalog", "search", "hide_complete"},
     "sort": {"by", "reverse"}, "selected": [slug, ...], "include_new": true,
     "known": [every slug of the asset list when saved], "hashes": {selected slug: files_hash},
     "remaining_bytes": ..., "failed": [slug, ...]}

"hashes" is an addition to the first spec (which had no way to tell that an asset changed since the job): it lets the
banner say how many of the selected assets were updated. "known" decides what is new: an asset in the list that is not
in "known". A file without "known" cannot tell, so then nothing counts as new (never select the whole library by mistake).
"""

import json
import logging
import os
import time
from pathlib import Path

from . import catalog_match
from .bulk_plan import TYPE_FILTERS, format_bytes, matches_filters

log = logging.getLogger(__name__)

JOB_NAME = ".pha_bulk_job.json"
VERSION = 1

RUNNING = "running"
INTERRUPTED = "interrupted"
COMPLETED = "completed"
STATES = (RUNNING, INTERRUPTED, COMPLETED)

RESOLUTIONS = ("2K", "4K", "8K", "16K", "HIGHEST")
DEFAULT_RESOLUTIONS = ["4K"]
SORT_FIELDS = ("NAME", "TYPE", "MAX", "ON_DISK", "DATE", "SIZE")


def job_path(lib_dir):
    return Path(lib_dir) / JOB_NAME


# --- Reading and writing --------------------------------------------------------------------------------------


def _strings(value):
    """A list of the strings in value (anything else gives [])."""
    return [s for s in value if isinstance(s, str)] if isinstance(value, list) else []


def _number(value, default=0):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def normalize(data):
    """A complete job dict from whatever was read, or None when it is not a job this add-on understands."""
    if not isinstance(data, dict):
        return None
    version = data.get("version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1 or version > VERSION:
        return None  # not ours, or written by a newer add-on: do not guess
    filters = data.get("filters") if isinstance(data.get("filters"), dict) else {}
    sort = data.get("sort") if isinstance(data.get("sort"), dict) else {}
    ftype = filters.get("type")
    state = data.get("state")
    resolutions = [r for r in _strings(data.get("resolutions")) if r in RESOLUTIONS]
    known = _strings(data["known"]) if isinstance(data.get("known"), list) else None
    hashes = data.get("hashes")
    return {
        "version": VERSION,
        "saved_at": _number(data.get("saved_at")),
        "finished_at": _number(data.get("finished_at")),
        "state": state if state in STATES else INTERRUPTED,  # a file that says nothing sensible did not finish cleanly
        "resolutions": list(dict.fromkeys(resolutions)) or list(DEFAULT_RESOLUTIONS),
        "filters": {
            "type": ftype if ftype == "ALL" or ftype in TYPE_FILTERS else "ALL",
            "catalog": filters["catalog"] if isinstance(filters.get("catalog"), str) and filters["catalog"] else "ALL",
            "search": filters["search"] if isinstance(filters.get("search"), str) else "",
            "hide_complete": filters.get("hide_complete") is True,
        },
        "sort": {
            "by": sort["by"] if sort.get("by") in SORT_FIELDS else "NAME",
            "reverse": sort.get("reverse") is True,
        },
        "selected": list(dict.fromkeys(_strings(data.get("selected")))),
        "include_new": data["include_new"] if isinstance(data.get("include_new"), bool) else True,
        "known": known,
        "hashes": (
            {k: v for k, v in hashes.items() if isinstance(k, str) and isinstance(v, str)}
            if isinstance(hashes, dict)
            else {}
        ),
        "remaining_bytes": max(0, _number(data.get("remaining_bytes"))),
        "failed": _strings(data.get("failed")),
    }


def load(lib_dir):
    """The remembered job of this library as a normalized dict, or None when there is none or it cannot be read."""
    path = job_path(lib_dir)
    try:
        with open(path, "rb") as f:
            data = json.loads(f.read().decode("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:  # UnicodeDecodeError and JSONDecodeError are ValueErrors
        log.warning(f"Ignoring unreadable bulk job file {path}: {type(e).__name__}: {e}")
        return None
    job = normalize(data)
    if job is None:
        log.warning(f"Ignoring bulk job file {path}: unknown format")
    return job


def save(lib_dir, job):
    """Write the job atomically. Raises OSError if it cannot (the caller decides it is not fatal)."""
    path = job_path(lib_dir)
    tmp = path.with_name(path.name + ".tmp")
    payload = json.dumps({**job, "version": VERSION}, indent=1).encode("utf-8")
    try:
        with open(tmp, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def make_job(state, resolutions, filters, sort, selected, include_new, known, hashes, now=None, **extra):
    """A job dict for the dialog's current choices (everything already plain Python)."""
    job = {
        "version": VERSION,
        "saved_at": now if now is not None else time.time(),
        "state": state,
        "resolutions": sorted(resolutions, key=RESOLUTIONS.index),
        "filters": dict(filters),
        "sort": dict(sort),
        "selected": list(selected),
        "include_new": bool(include_new),
        "known": list(known),
        "hashes": dict(hashes),
    }
    job.update(extra)
    return job


# --- What changed since the job --------------------------------------------------------------------------------


def new_since(job, assets, catalogs=None):
    """Slugs in `assets` ({slug: asset dict}, list order) that were not in the list when the job was saved and match
    the job's filters (type, catalog, search; Hide complete does not apply to an asset nobody has downloaded)."""
    known = job.get("known")
    if known is None:
        return []
    known = set(known)
    filters = dict(job["filters"], hide_complete=False)
    ids = None
    if filters["catalog"] != "ALL":
        catalogs = catalogs if catalogs is not None else catalog_match.load_catalogs()
        ids = catalog_match.catalog_descendants(filters["catalog"], catalogs)
    out = []
    for slug, asset in assets.items():
        if slug in known:
            continue
        own = None
        if ids is not None:
            try:
                own = catalog_match.catalog_for(asset.get("type", 0), [c.lower() for c in asset.get("categories") or ()], catalogs)
            except (KeyError, ValueError):
                own = None
        if matches_filters(slug, asset, filters, ids, own):
            out.append(slug)
    return out


def updated_since(job, assets):
    """Slugs the job had selected whose files_hash is now different (the asset was updated on the server). Only
    assets whose hash the job recorded can be told."""
    out = []
    for slug in job["selected"]:
        old = job["hashes"].get(slug)
        new = (assets.get(slug) or {}).get("files_hash")
        if old and new and old != new:
            out.append(slug)
    return out


# --- The banner -----------------------------------------------------------------------------------------------


def ago(seconds):
    """"just now", "5 minutes ago", "3 hours ago", "12 days ago", "2 months ago"."""
    seconds = max(0, int(seconds))
    for unit, size in (("month", 30 * 86400), ("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= size:
            n = seconds // size
            return f"{n} {unit}{'' if n == 1 else 's'} ago"
    return "just now"


def banner(job, now, bytes_left, n_new, n_updated):
    """(kind, text) for the top of the dialog: kind "interrupted" or "completed"; None when there is no job.

    bytes_left is what the dialog would download now for the restored selection. An interrupted job reports it as
    what the last run left over; a completed one reports what happened since."""
    if job is None:
        return None
    if job["state"] != COMPLETED:  # "running" with nothing running means the last run did not end properly
        return INTERRUPTED, f"Your last bulk download stopped with {format_bytes(bytes_left)} left. Press Download to resume."
    when = ago(now - (job["finished_at"] or job["saved_at"]))
    head = f"Last bulk download finished {when}."
    if not (n_new or n_updated) and not bytes_left:
        return COMPLETED, "Everything from your last bulk download is up to date."
    if not (n_new or n_updated):
        text = f"{head} {format_bytes(bytes_left)} of it is not on disk."
    else:
        text = f"{head} Since then: {n_new} new, {n_updated} updated assets, {format_bytes(bytes_left)}."
    if job["failed"]:
        n = len(job["failed"])
        text += f" {n} asset{'' if n == 1 else 's'} failed last time."
    return COMPLETED, text
