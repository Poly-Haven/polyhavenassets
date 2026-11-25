"""Bulk Delete: scan the library, plan and confirm a delete, run it. All disk work is in worker threads that never touch
bpy (utils/bulk_delete.py); these operators own the main-thread side: the progress bar, the dialog and the list.

    pha.bulk_delete_scan      "Scan Library": fills the list from the info.json of every built asset (local only, no network)
    pha.bulk_delete           "Delete Selected Files...": plans the delete from the disk as it is now, then opens
    pha.bulk_delete_confirm   the confirmation dialog; OK starts
    pha.bulk_delete_run       the delete, which re-plans from disk again and only removes files the user confirmed

Only resolution files above 1K are ever removed (see utils/bulk_delete.py). Registered by ui/prefs_bulk_delete.py.

The list remembers the library folder it was scanned in (state.library). A delete acts on that folder, never on whatever the
preference names now, and is refused (with a "Scan again") when the two differ.

Every job owns its cancel Event (utils/live_jobs.py), and no job may start while an earlier job's thread is still alive.
"""

import json
import logging
import os
from pathlib import Path

import bpy

from ..utils import bulk_state, download_stream, live_jobs, progress
from ..utils import bulk_delete as engine
from ..utils.abspath import abspath
from ..utils.bulk_plan import format_bytes
from ..utils.bulk_prepare import PrepareState
from ..utils.get_asset_lib import get_asset_lib
from ..utils.get_asset_list import unwrap_asset_list

log = logging.getLogger(__name__)

# What the confirmation dialog shows and the run executes. Plain data on the main thread; the dialog is modal, so
# nothing changes it in between.
pending = None
last_report = ""  # shown under the list in the preferences
scan_info = {"unknown": 0, "skipped": 0}
_reselect = set()  # slugs to select again after the rescan that follows a delete (the ones that had failures)


def library_dir(context):
    """(lib_dir, error): the "Poly Haven" asset library's folder."""
    asset_lib = get_asset_lib(context)
    if asset_lib is None:
        return None, 'First open Preferences > File Paths and create an asset library named "Poly Haven"'
    lib_dir = abspath(asset_lib.path)
    if not lib_dir.exists():
        return None, "Asset library path not found! Please check the folder still exists"
    return lib_dir, None


LIBRARY_CHANGED = "The library folder changed. Scan again."


def chosen_resolutions(state):
    return tuple(sorted(state.delete_resolutions))


def resolution_text(chosen):
    named = {"HIGHEST": "each asset's highest", "ABOVE_16K": "Above 16K"}
    return ", ".join(named.get(c, c) for c in sorted(chosen, key=lambda c: (c == "ABOVE_16K", len(c), c)))


def same_library(a, b):
    """Do two library paths name the same folder?"""
    if not a or not b:
        return False
    return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(os.path.realpath(str(b)))


def library_changed(state, lib_dir):
    """True when the list was scanned in another folder than lib_dir (the preference's, now). Before any scan there is
    nothing to be out of date."""
    return state.scanned_at != 0 and not same_library(state.library, lib_dir)


# --- The open file --------------------------------------------------------------------------------------------


def open_file_image_users(paths):
    """How many images of the open file (HDRIs included: a world's environment texture is an image) read one of these
    files. paths is DeletePlan.paths (normcased real paths). Main thread only. Packed images and generated ones do not
    read the disk."""
    count = 0
    for img in bpy.data.images:
        if img.source != "FILE" or not img.filepath or img.packed_file is not None:
            continue
        try:
            path = bpy.path.abspath(img.filepath, library=img.library)
            if os.path.normcase(os.path.realpath(path)) in paths:
                count += 1
        except (OSError, ValueError, RuntimeError):
            continue
    return count


# --- A background job -----------------------------------------------------------------------------------------


class _Job:
    def __init__(self):
        self.state = PrepareState()  # its Event is this job's own cancel flag
        self.error = None
        self.result = None
        self.lib = ""  # the folder this job works in


class _ThreadedOperator:
    """The shared shape of the three jobs: a worker thread with a PrepareState, a 0.1 s timer on the window, the
    statusbar progress and its cancel X. A subclass sets word and implements work(job, args) and done(context, job)."""

    bl_options = {"INTERNAL"}
    word = "Working"
    _timer = None
    th = None
    job = None

    @classmethod
    def poll(cls, context):
        return live_jobs.idle(cls, context)

    def start(self, context, work, *args, lib=""):
        if live_jobs.busy():  # an earlier job's thread is still stopping
            self.report({"WARNING"}, live_jobs.STILL_STOPPING)
            return {"CANCELLED"}
        job = self.job = _Job()
        job.lib = lib
        word = self.word  # the thread must not read the operator (an RNA struct)

        def run():
            try:
                job.result = work(job.state, *args)
            except Exception as e:
                log.exception(f"{word} failed")
                job.error = f"[{type(e).__name__}] {word} failed: {e}"

        progress.init(context, 1, word=word)  # Holds poll() shut; the real total comes with the first update
        self.th = live_jobs.spawn("pha_bulk_delete", job.state.event, run).thread
        wm = context.window_manager
        self._timer = live_jobs.add_timer(wm, context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def _finish(self, context):
        if self._timer is not None:
            live_jobs.remove_timer(context.window_manager, self._timer)
            self._timer = None
        progress.end(context)

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        state = self.job.state
        if download_stream.user_cancel_requested():  # the statusbar X: this job's own flag, nobody else's
            state.request_cancel()
        if state.total:
            context.window_manager.pha_props.progress_total = state.total
        progress.update(context, state.done, state.text)
        if self.th.is_alive():
            return {"PASS_THROUGH"}
        self.th.join()
        self._finish(context)
        if self.job.error:
            self.report({"ERROR"}, self.job.error)
            return {"CANCELLED"}
        return self.done(context, self.job)

    def cancel(self, context):
        """Blender ends the modal from outside (add-on disabled, file loaded, quit): stop the worker, write nothing."""
        if self.job is not None:
            self.job.state.request_cancel()
        try:
            self._finish(context)
        except Exception:  # the add-on's properties may be gone already
            log.exception("Bulk Delete: could not clean up after the operator was cancelled from outside")


# --- Scan -----------------------------------------------------------------------------------------------------


def load_asset_list(lib_dir):
    """(error, {slug: asset}) from the library's cached asset list, which Fetch writes. Never the network."""
    path = lib_dir / "asset_list_cache.json"
    try:
        with open(path, "r") as f:
            assets = unwrap_asset_list(json.load(f))
    except FileNotFoundError:
        return "No asset list yet. Run Fetch once so the add-on knows the library's assets", None
    except (OSError, ValueError):
        return "The cached asset list could not be read. Run Fetch to refresh it", None
    if not isinstance(assets, dict) or not assets:
        return "The cached asset list is empty. Run Fetch to refresh it", None
    return None, assets


def fill_state(state, result, reselect=()):
    first = state.scanned_at == 0
    bulk_state.fill(state, result.assets, result.entries, result.disk, mode="DELETE", selected=reselect)
    if first:  # the panel's defaults
        bulk_state.apply_settings(state, hide_complete=True, sort_by="SIZE", sort_reverse=True)
    scan_info.update(unknown=len(result.unknown), skipped=result.skipped)


class PHA_OT_bulk_delete_scan(_ThreadedOperator, bpy.types.Operator):
    bl_idname = "pha.bulk_delete_scan"
    bl_label = "Scan Library"
    bl_description = "Looks at the files on disk to list the resolutions that can be deleted. Nothing is deleted or downloaded"
    word = "Scanning library"

    def execute(self, context):
        lib_dir, error = library_dir(context)
        if error:
            self.report({"ERROR"}, error)
            return {"CANCELLED"}
        # The list is what is in the library's folders (every info.json), not the cached asset list: Fetch writes that
        # one type at a time
        return self.start(context, lambda state: engine.run_scan(lib_dir, None, state), lib=str(lib_dir))

    def done(self, context, job):
        if job.result is None:  # cancelled
            self.report({"INFO"}, "Scan cancelled")
            return {"CANCELLED"}
        state = context.window_manager.pha_props.bulk_delete
        fill_state(state, job.result, _reselect)
        state.library = job.lib
        _reselect.clear()
        return {"FINISHED"}


# --- Plan, confirm, delete ------------------------------------------------------------------------------------


class PHA_OT_bulk_delete(_ThreadedOperator, bpy.types.Operator):
    bl_idname = "pha.bulk_delete"
    bl_label = "Delete Selected Files..."
    bl_description = "Deletes the chosen resolutions of the selected assets from disk, after a confirmation. 1K files are always kept"
    word = "Checking files to delete"

    @classmethod
    def poll(cls, context):
        return live_jobs.idle(cls, context) and pending is None

    def execute(self, context):
        global last_report
        state = context.window_manager.pha_props.bulk_delete
        lib_dir, error = library_dir(context)
        if error:
            self.report({"ERROR"}, error)
            return {"CANCELLED"}
        if library_changed(state, lib_dir):  # the preference points somewhere else than where the list was scanned
            self.report({"ERROR"}, LIBRARY_CHANGED)
            return {"CANCELLED"}
        lib_dir = Path(state.library)  # the scanned folder: what the list is about
        entries = bulk_state.selected_entries(state)
        if not entries:
            self.report({"WARNING"}, "No assets are selected")
            return {"CANCELLED"}
        chosen = chosen_resolutions(state)
        if not chosen:
            self.report({"WARNING"}, "Choose the resolutions to delete first")
            return {"CANCELLED"}
        last_report = ""
        self.ctx = (entries, chosen, lib_dir)
        return self.start(context, lambda st: engine.make_plan(entries, chosen, lib_dir, st), lib=str(lib_dir))

    def done(self, context, job):
        global pending
        plan = job.result
        if plan is None:
            self.report({"INFO"}, "Cancelled, nothing was deleted")
            return {"CANCELLED"}
        if not plan.file_count:
            self.report({"INFO"}, "Nothing to delete: the selected assets have none of the chosen resolutions on disk")
            return {"FINISHED"}
        entries, chosen, lib_dir = self.ctx
        pending = {
            "plan": plan,
            "entries": [e for e in entries if e.slug in plan.files],
            "chosen": chosen,
            "lib_dir": lib_dir,
            "open_users": open_file_image_users(plan.paths),
        }
        try:
            bpy.ops.pha.bulk_delete_confirm("INVOKE_DEFAULT")  # the dialog's cancel() clears `pending` if dismissed
        except Exception:
            pending = None
            raise
        return {"FINISHED"}


class PHA_OT_bulk_delete_confirm(bpy.types.Operator):
    bl_idname = "pha.bulk_delete_confirm"
    bl_label = "Delete Files"
    bl_description = "Confirms the delete that Delete Selected Files planned"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return pending is not None

    def invoke(self, context, event):
        global pending
        lib_dir, _error = library_dir(context)
        if lib_dir is None or not same_library(pending["lib_dir"], lib_dir):  # changed since the plan was made
            pending = None
            self.report({"ERROR"}, LIBRARY_CHANGED)
            return {"CANCELLED"}
        plan = pending["plan"]
        return context.window_manager.invoke_props_dialog(
            self, width=420, title="Delete Files", confirm_text=f"Delete {format_bytes(plan.bytes)}"
        )

    def draw(self, context):
        plan, chosen, users = pending["plan"], pending["chosen"], pending["open_users"]
        col = self.layout.column(align=True)
        col.label(
            text=f"Permanently delete {plan.file_count:,} files ({format_bytes(plan.bytes)}) from {plan.asset_count:,} assets?",
            icon="ERROR",
        )
        col.label(text=f"Library: {pending['lib_dir']}", icon="BLANK1")
        col.label(text=f"Resolutions: {resolution_text(chosen)}. 1K files are always kept.", icon="BLANK1")
        col.label(text="You can download them again at any time.", icon="BLANK1")
        if users:
            row = self.layout.row()
            row.alert = True
            noun = "image" if users == 1 else "images"
            verb = "uses" if users == 1 else "use"
            row.label(text=f"{users:,} {noun} in the open file {verb} these files and will go missing.", icon="ERROR")

    def execute(self, context):
        global pending
        if pending is None:
            return {"CANCELLED"}
        lib_dir, _error = library_dir(context)
        if lib_dir is None or not same_library(pending["lib_dir"], lib_dir):
            pending = None
            self.report({"ERROR"}, LIBRARY_CHANGED)
            return {"CANCELLED"}
        try:
            bpy.ops.pha.bulk_delete_run("INVOKE_DEFAULT")
        except RuntimeError as e:  # its poll failed (a job is still stopping): nothing runs, and Delete must not stay greyed out
            pending = None
            self.report({"ERROR"}, f"Could not start the delete: {e}")
        return {"FINISHED"}

    def cancel(self, context):
        global pending
        pending = None


class PHA_OT_bulk_delete_run(_ThreadedOperator, bpy.types.Operator):
    bl_idname = "pha.bulk_delete_run"
    bl_label = "Delete Files"
    bl_description = "Runs the confirmed delete"
    word = "Deleting files"

    @classmethod
    def poll(cls, context):
        return live_jobs.idle(cls, context) and pending is not None

    def execute(self, context):
        global pending
        job, pending = pending, None  # one confirmation runs once
        self.chosen = job["chosen"]
        entries, chosen, lib_dir, confirmed = job["entries"], job["chosen"], job["lib_dir"], job["plan"].files
        return self.start(context, lambda st: engine.run_delete(entries, chosen, lib_dir, confirmed, st))

    def done(self, context, job):
        global last_report
        res = job.result
        text = f"Deleted {res.deleted:,} files, freed {format_bytes(res.freed)}"
        if res.cancelled:
            text += " (cancelled)"
        if res.failures:
            for slug, rel, message in res.failures:
                log.warning(f"Bulk delete: could not delete {slug}/{rel}: {message}")
            slug, rel, message = res.failures[0]
            text += f". {len(res.failures):,} files could not be deleted (first: {slug}/{rel}: {message}). See the system console"
        last_report = text
        self.report({"WARNING" if res.failures else "INFO"}, text)
        # The list is stale now: rescan, keeping the assets that still have something left to delete selected
        _reselect.update(res.failed_slugs)
        if bpy.ops.pha.bulk_delete_scan.poll():
            bpy.ops.pha.bulk_delete_scan("INVOKE_DEFAULT")
        return {"FINISHED"}


classes = (PHA_OT_bulk_delete_scan, PHA_OT_bulk_delete, PHA_OT_bulk_delete_confirm, PHA_OT_bulk_delete_run)
