import bpy
import json
import logging
import requests
import subprocess
from shutil import copy as copy_file
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep
from ..constants import REQ_HEADERS, REQ_TIMEOUT
from .. import ephemeral
from ..utils.download_file import download_file
from ..utils.get_asset_lib import get_asset_lib
from ..utils.get_asset_list import get_asset_list
from ..utils.abspath import abspath
from ..utils.asset_paths import asset_dir
from ..utils import http_pool, live_jobs, milestones, progress
from .. import icons
from .. import __package__ as base_package

log = logging.getLogger(__name__)

MILESTONES_BUDGET = 5  # seconds from the start of a fetch that the funding milestones may hold it up, in all


def update_asset(context, slug, info, lib_dir, revalidate, dry_run=False):
    """
    Download asset if it doesn't exist.
    If dry_run is True, return a boolean indicating whether the asset exists.
    """
    if context.window_manager.pha_props.progress_cancel:
        return (None, None)

    do_download = False
    folder = asset_dir(lib_dir, slug, info["type"])
    info_fp = folder / "info.json"
    asset_exists = info_fp.exists()
    if not asset_exists and not revalidate:
        # Download new assets, but only if we're not revalidating.
        do_download = True
    elif asset_exists and revalidate:
        # Force "download" (which skips existing files with matching hashes) of all existing assets.
        do_download = True
    elif asset_exists:
        with open(info_fp, "r") as f:
            try:
                old_info = json.load(f)
            except json.decoder.JSONDecodeError:
                error = f"Error parsing {info_fp}, forcing download"
                log.error(error)
                do_download = True
                old_info = {}
        if old_info.get("locked"):
            # A locked early-access placeholder made by the v2 extension in a shared library. This add-on
            # only lists the asset when it can download it, so replace the placeholder with the real thing.
            log.info(f"{slug} is a locked placeholder, downloading")
            do_download = True
        fields_to_compare = ["files_hash", "categories", "tags", "authors", "name"]
        for field in fields_to_compare:
            if field not in old_info or old_info[field] != info[field]:
                log.info(f"{slug} {field} has changed, updating")
                do_download = True

    if do_download:
        if dry_run:
            return (None, False)
        error = download_asset(slug, info, folder, info_fp)
        if error:
            return (error, None)
        else:
            return (None, slug)
    if dry_run:
        return (None, True)
    return (None, None)


def download_asset(slug, info, folder, info_fp):
    prefs = bpy.context.preferences.addons[base_package].preferences
    url = f"https://api.polyhaven.com/files/{slug}"
    verify_ssl = not prefs.disable_ssl_verify
    try:
        res = requests.get(url, headers=REQ_HEADERS, verify=verify_ssl, timeout=REQ_TIMEOUT)
    except Exception as e:
        msg = f"[{type(e).__name__}] Error retrieving {url}"
        log.error(msg)
        return msg

    if res.status_code != 200:
        msg = f"Error retrieving file list for {slug}, status code: {res.status_code}"
        log.error(msg)
        return msg

    info["files"] = res.json()
    info_fp.parent.mkdir(parents=True, exist_ok=True)

    log.info(f"Downloading {slug}")
    res = "1k"  # Download lowest resolution by default

    if bpy.context.window_manager.pha_props.progress_cancel:
        return f"Cancelled {slug}"

    thumbnail_file = folder / "thumbnail.webp"
    # The API's own URL rather than one built here. It carries the asset's img_version, so whenever
    # this runs it gets the current render rather than a year-stale cached one, and an explicit
    # format=webp, so the bytes always match the .webp filename above. A URL without it got
    # whatever format the first client through the CDN happened to accept - in practice usually a
    # PNG four times the size, since requests sends Accept: */*.
    # Built by hand only as a fallback, for an asset dict that somehow lacks the field.
    thumbnail_url = info.get("thumbnail_url") or (
        f"https://cdn.polyhaven.com/asset_img/thumbs/{slug}.png?width=256&height=256&format=webp"
    )
    error = download_file(thumbnail_url, thumbnail_file)

    if bpy.context.window_manager.pha_props.progress_cancel:
        return f"Cancelled {slug}"

    if error:
        # Retry with alternate CDN, which serves the same files from the same origin.
        log.debug(f"Failed to get {slug} thumbnail from cdn.polyhaven.com, retrying with cdn.polyhaven.org")
        fallback_url = thumbnail_url.replace("://cdn.polyhaven.com/", "://cdn.polyhaven.org/", 1)
        error = download_file(fallback_url, thumbnail_file)

    if bpy.context.window_manager.pha_props.progress_cancel:
        return f"Cancelled {slug}"

    if error:
        return error

    if info["type"] > 0:  # Textures and models
        blend = info["files"]["blend"][res]["blend"]
        blend_file = folder / f"{slug}.blend"
        executor = ThreadPoolExecutor(max_workers=10)
        threads = []
        t = executor.submit(download_file, blend["url"], blend_file, blend["md5"])
        threads.append(t)
        for sub_path, incl in blend["include"].items():
            t = executor.submit(download_file, incl["url"], folder / sub_path, incl["md5"])
            threads.append(t)
        while any(t._state != "FINISHED" for t in threads):
            sleep(0.1)  # Block until all downloads are complete
        if bpy.context.window_manager.pha_props.progress_cancel:
            return f"Cancelled {slug}"
        thread_errors = [t.result() for t in threads if t.result() is not None]
        if any(thread_errors):
            return thread_errors[0]
        mark_asset(blend_file, slug, info, thumbnail_file)
    else:  # HDRIs
        url = info["files"]["hdri"][res]["hdr"]["url"]
        hdr_file = folder / Path(url).name
        error = download_file(url, hdr_file, info["files"]["hdri"][res]["hdr"]["md5"])
        if bpy.context.window_manager.pha_props.progress_cancel:
            return f"Cancelled {slug}"
        if error:
            return error
        make_hdr_blend(hdr_file, slug, info, thumbnail_file)

    if bpy.context.window_manager.pha_props.progress_cancel:
        return f"Cancelled {slug}"

    with info_fp.open("w") as f:
        f.write(json.dumps(info, indent=4))

    return None


def mark_asset(blend_file, slug, info, thumbnail_file):
    script_path = Path(__file__).parents[1] / "utils" / "make_blend.py"
    subprocess.call(
        [
            bpy.app.binary_path,
            "--background",
            blend_file,
            "--factory-startup",
            "--python",
            script_path,
            "--",
            slug,
            str(info["type"]),
            thumbnail_file,
            ", ".join(info["authors"].keys()),
            ";".join(info["categories"]),
            ";".join(info["tags"]),
            ";".join(str(x) for x in info["dimensions"]) if "dimensions" in info else "NONE",
            "NONE",
        ]
    )


def make_hdr_blend(hdr_file, slug, info, thumbnail_file):
    script_path = Path(__file__).parents[1] / "utils" / "make_blend.py"
    template_blend = Path(__file__).parents[1] / "utils" / "hdri_template.blend"
    subprocess.call(
        [
            bpy.app.binary_path,
            "--background",
            template_blend,
            "--factory-startup",
            "--python",
            script_path,
            "--",
            slug,
            "0",
            thumbnail_file,
            ", ".join(info["authors"].keys()),
            ";".join(info["categories"]),
            ";".join(info["tags"]),
            "NONE",
            hdr_file,
        ]
    )


def show_milestone_ring(ring, ea_assets=None):
    """MAIN THREAD. Put the ring a fetch prepared (utils/milestones.py: (lines, pixels, link), or None for nothing to
    show) and the early access count in the asset browser sidebar, which only reads ephemeral."""
    ephemeral.ea_assets = ea_assets
    if ring is None:
        ephemeral.milestone_ring = None
        icons.clear_ring()
    else:
        lines, pixels, link = ring
        ephemeral.milestone_ring = {"icon_id": icons.set_ring(pixels), "lines": lines, "link": link}
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "FILE_BROWSER":
                area.tag_redraw()


class PHA_OT_pull_from_polyhaven(bpy.types.Operator):
    bl_idname = "pha.pull_from_polyhaven"
    bl_label = "Fetch assets from polyhaven.com"
    bl_description = "Updates the local asset library with new assets from polyhaven.com"
    bl_options = set()

    asset_type: bpy.props.StringProperty(default="all")
    revalidate: bpy.props.BoolProperty(default=False)

    prog = 0
    prog_text = None
    num_downloaded = 0
    recently_downloaded = []
    _timer = None
    th = None
    milestone_ring = None
    ea_assets = None

    @classmethod
    def poll(self, context):
        if bpy.app.version_string < "3.2.0":
            return False
        return context.window_manager.pha_props.progress_total == 0

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def modal(self, context, event):
        if event.type == "TIMER":
            progress.update(context, self.prog, self.prog_text)
            ephemeral.recently_downloaded = self.recently_downloaded

            if not self.th.is_alive():
                log.debug("FINISHED ALL THREADS")
                live_jobs.remove_timer(context.window_manager, self._timer)
                progress.end(context)
                self.th.join()
                prog_word = "Revalidated" if self.revalidate else "Downloaded"
                self.report(
                    {"INFO"}, f"{prog_word} {self.num_downloaded} asset{'s' if self.num_downloaded != 1 else ''}"
                )
                try:
                    bpy.ops.asset.library_refresh()
                except RuntimeError:
                    # Context has changed
                    pass
                try:
                    show_milestone_ring(self.milestone_ring, self.ea_assets)
                except Exception as e:
                    log.error(f"[{type(e).__name__}] Could not show the milestone ring: {e}")
                return {"FINISHED"}

        return {"PASS_THROUGH"}

    def execute(self, context):
        import threading

        self.milestone_ring = self.ea_assets = None  # a repeated run must not show the last run's ring

        def milestones_task(holder, ring_icon):
            try:  # never lets the milestones fail the fetch
                holder["ring"], holder["ea"] = milestones.prepare(ring_icon)
            except Exception as e:
                log.error(f"[{type(e).__name__}] Could not prepare the milestone ring: {e}")

        def long_task(self, assets, asset_lib, ring_job):
            assets_to_fetch = {}
            progress.init(context, 1, word="Checking...")
            for slug, asset in assets.items():
                error, exists = update_asset(
                    context, slug, asset, abspath(asset_lib.path), self.revalidate, dry_run=True
                )
                if not exists:
                    assets_to_fetch[slug] = asset
            progress.init(context, len(assets_to_fetch), word="Checking" if self.revalidate else "Downloading")
            executor = ThreadPoolExecutor(max_workers=20)
            threads = []
            for slug, asset in assets_to_fetch.items():
                t = executor.submit(update_asset, context, slug, asset, abspath(asset_lib.path), self.revalidate)
                threads.append(t)

            finished_threads = []
            while True:
                for tt in threads:
                    if tt._state == "FINISHED":
                        if tt not in finished_threads:
                            finished_threads.append(tt)
                            self.prog += 1
                            error, result = tt.result()
                            if error:
                                self.report({"ERROR"}, error)
                            if result is not None:
                                self.num_downloaded += 1
                                prog_word = "Revalidated" if self.revalidate else "Downloaded"
                                self.prog_text = f"{prog_word} {result}"
                                self.recently_downloaded.append(result)
                if all(t._state == "FINISHED" for t in threads):
                    break
                sleep(0.5)

            try:  # the milestones ran alongside; one that is not done by the deadline is dropped, whenever it ends
                ring_thread, holder, deadline = ring_job
                ring_thread.join(timeout=max(0, deadline - monotonic()))
                if not ring_thread.is_alive():
                    self.milestone_ring, self.ea_assets = holder["ring"], holder["ea"]
            except Exception as e:
                log.error(f"[{type(e).__name__}] Could not collect the milestone ring: {e}")

        asset_lib = get_asset_lib(context)
        if asset_lib is None:
            self.report(
                {"ERROR"},
                'First open Preferences > File Paths and create an asset library named "Poly Haven"',
            )
            return {"CANCELLED"}
        if not abspath(asset_lib.path).exists():
            self.report(
                {"ERROR"},
                "Asset library path not found! Please check the folder still exists",
            )
            return {"CANCELLED"}

        if self.asset_type not in ["hdris", "textures", "models", "all"]:
            self.report(
                {"ERROR"},
                f"Type {self.asset_type} is not a valid asset type",
            )
            return {"CANCELLED"}

        error, assets = get_asset_list(self.asset_type, True)
        if error:
            self.report({"ERROR"}, error)
            return {"CANCELLED"}

        catalog_file = abspath(asset_lib.path) / "blender_assets.cats.txt"
        if not catalog_file.exists():
            catalog_file.parent.mkdir(parents=True, exist_ok=True)  # Juuuust in case the library folder was removed
            default_catalog_file = Path(__file__).parents[1] / "blender_assets.cats.txt"
            copy_file(default_catalog_file, catalog_file)

        http_pool.refresh_verify()  # the milestones thread's request reuses the SSL preference read here
        holder = {"ring": None, "ea": None}
        deadline = monotonic() + MILESTONES_BUDGET
        ring_thread = threading.Thread(
            target=milestones_task, args=(holder, icons.icon_pixels("polyhaven")), daemon=True
        )
        ring_thread.start()
        self.th = threading.Thread(target=long_task, args=(self, assets, asset_lib, (ring_thread, holder, deadline)))

        self.th.start()

        prog_word = "Revalidating" if self.revalidate else "Downloading"
        self.report({"INFO"}, f"{prog_word} in background...")

        ephemeral.recently_downloaded = []
        context.window_manager.pha_props.new_assets = 0

        wm = context.window_manager
        self._timer = live_jobs.add_timer(wm, context.window)  # unregister() removes it if the add-on is disabled mid-fetch
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}
