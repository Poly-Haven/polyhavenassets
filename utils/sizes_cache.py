"""The per-library file-size cache for Bulk Download: <library>/.pha_sizes_cache.json.gz. Pure Python (no bpy).

One consolidated file instead of reading ~2,400 info.json files. Per slug:
    {"h": files_hash, "t": type, "r": {res: [[rel_path, bytes], ...]}, "d": {res: bytes_present_on_disk}}
An entry is valid only while "h" equals the asset list's files_hash (and "t" its type), so validating the whole
library is one dict lookup per asset. "r" is bulk_plan.res_files_to_cache() (no URLs or md5s). "d" is a courtesy from
the last disk check; the disk is always re-scanned, so it is never trusted.

The file is replaced atomically (temp file in the same folder, then os.replace), so a crash or a cancel leaves either
the old complete file or the new complete file. A missing, truncated, corrupt or wrong-version file reads as empty.
"""

import gzip
import json
import logging
import os
from pathlib import Path

from .bulk_plan import res_files_from_cache, res_files_to_cache

log = logging.getLogger(__name__)

CACHE_NAME = ".pha_sizes_cache.json.gz"
VERSION = 1


def cache_path(lib_dir):
    return Path(lib_dir) / CACHE_NAME


def load(lib_dir):
    """{slug: entry} from the cache file, or {} when there is no usable file."""
    path = cache_path(lib_dir)
    try:
        with gzip.open(path, "rb") as f:
            data = json.loads(f.read().decode("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, EOFError, ValueError) as e:  # gzip.BadGzipFile and zlib.error are OSError/EOFError subclasses
        log.warning(f"Ignoring unreadable sizes cache {path}: {type(e).__name__}: {e}")
        return {}
    if not isinstance(data, dict) or data.get("v") != VERSION or not isinstance(data.get("assets"), dict):
        log.warning(f"Ignoring sizes cache {path}: unknown format")
        return {}
    return data["assets"]


def make_entry(files_hash, type, res_files, disk=None):
    return {
        "h": files_hash,
        "t": type,
        "r": res_files_to_cache(res_files),
        "d": {res: int(b) for res, b in (disk or {}).items()},
    }


def entry_res_files(entry, files_hash, type):
    """The normalized res_files of a cache entry, or None when it is not valid for this asset (no hash to compare,
    another files_hash, another type, or a malformed entry). Never raises."""
    try:
        if not files_hash or entry.get("h") != files_hash or entry.get("t") != type:
            return None
        rows = entry["r"]
        res_files = res_files_from_cache(rows)
        # res_files_from_cache skips rows it rejects (malformed, unsafe names); a cache entry that lost any is damaged
        if not res_files or any(len(res_files.get(res, ())) != len(r) for res, r in rows.items()):
            return None
        return res_files
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def save(lib_dir, entries):
    """Write the cache atomically. Raises OSError if it cannot (the caller decides it is not fatal)."""
    path = cache_path(lib_dir)
    tmp = path.with_name(path.name + ".tmp")
    payload = json.dumps({"v": VERSION, "assets": entries}, separators=(",", ":")).encode("utf-8")
    try:
        with open(tmp, "wb") as raw:
            with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=6, mtime=0) as gz:
                gz.write(payload)
            raw.flush()
            os.fsync(raw.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
