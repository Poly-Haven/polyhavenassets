"""The Bulk Download dialog (pha.bulk_download) and the background job it starts (pha.bulk_download_job).

The prepare operator (bulk_download_prepare.py) fills the list and calls open_dialog(); OK in the dialog checks the choices
and, if they are fine, starts the job. A refused OK (nothing selected, not enough space) reports why and opens the dialog
again at once, with everything as it was, from a timer, because an operator cannot reopen its own dialog from execute().

The job is a modal operator with a 0.1 s window timer, like Fetch: the work is utils/bulk_download_job.py on a daemon thread
that never touches bpy, and the timer copies the status bar's cancel flag to the job's own event and the thread's progress
to the status bar. register()/unregister() at the bottom handle everything the feature needs (the list too).

Each job (and each prepare) owns its cancel event and nothing clears it, and nothing new starts while an earlier job's thread
is still alive (utils/live_jobs.py): a cancelled job that has not stopped yet can never come back to life.
"""

import json
import logging
import shutil
import time
from pathlib import Path
from time import monotonic

import bpy

from .. import ephemeral
from ..ui import bulk_banner, bulk_common
from ..utils import bulk_job, bulk_prepare, bulk_remember, bulk_state, download_stream, http_pool, live_jobs, progress
from ..utils.abspath import abspath
from ..utils.bulk_download_job import BulkDownloadJob, terminate_children
from ..utils.bulk_plan import SPARE_BYTES, enough_space, format_bytes
from ..utils.get_asset_lib import get_asset_lib
from ..utils.get_asset_list import unwrap_asset_list
from . import bulk_download_prepare, bulk_download_reset

log = logging.getLogger(__name__)

DIALOG_WIDTH = 900
CANCEL_GRACE = 1.0  # seconds a cancelled job gets to stop before the operator ends anyway

_space = {"free": None, "drive": "", "lib": None}  # the disk under the library, read when the dialog opens
_MB = 1024 * 1024


# --- Shared helpers -------------------------------------------------------------------------------------------


def library_dir(context):
    """(path, None) of the Poly Haven library, or (None, error message) with Fetch's wording."""
    asset_lib = get_asset_lib(context)
    if asset_lib is None:
        return None, 'First open Preferences > File Paths and create an asset library named "Poly Haven"'
    lib_dir = abspath(asset_lib.path)
    if not lib_dir.exists():
        return None, "Asset library path not found! Please check the folder still exists"
    return lib_dir, None


def drive_name(lib_dir):
    """"D:" on Windows, else the library's mount point or its folder name."""
    p = Path(lib_dir)
    return p.drive or p.anchor or p.name


def read_space(lib_dir):
    """Free bytes under the library now (also remembered for the dialog's free-space text)."""
    free = shutil.disk_usage(lib_dir).free
    _space.update(free=free, drive=drive_name(lib_dir), lib=str(lib_dir))
    return free


def space_message(free, bytes_, drive):
    """The one sentence the warning row, the status bar report and the tests share. Same figures as the summary line:
    the selection's bytes plus the 1 GB spare, against what is free."""
    return (
        f"Not enough free space on {drive} — {format_bytes(bytes_)} to download plus {format_bytes(SPARE_BYTES)} spare, "
        f"but only {format_bytes(free)} free."
    )


def refusal(state, summary, lib_dir):
    """Why OK cannot go ahead: (report level, message), or None. Checked in this order: nothing selected, nothing
    to fetch, not enough space."""
    if not summary.selected:
        return "WARNING", "Nothing selected"
    if not summary.bytes and not summary.unknown:
        return "INFO", "Everything selected is already downloaded"
    if not summary.bytes and summary.unknown == summary.selected:
        return "WARNING", "File sizes are unknown for everything selected. Open Bulk Download again later to retry"
    try:
        free = read_space(lib_dir)
    except OSError as e:
        log.warning(f"Could not read the free space of {lib_dir}: {e}")
        return None
    if not enough_space(free, summary.bytes):
        return "ERROR", space_message(free, summary.bytes, drive_name(lib_dir))
    return None


def ordered_selection(state):
    """(entries, assets) of every selected row, hidden ones included, in the order the list is sorted now."""
    d = bulk_state.get_data(state)
    if d is None:
        return [], {}
    order = d.order(state.sort_by, state.sort_reverse)
    index = {s: i for i, s in enumerate(d.slugs)}
    chosen = sorted(bulk_state.selected_slugs(state), key=lambda s: order[index[s]])
    return [d.entries[index[s]] for s in chosen], {s: d.assets[index[s]] for s in chosen}


def megabytes(n):
    return n / _MB


def done_text(done, total):
    """"12.3 / 119.7 GB": the units are said once when both sides have the same."""
    a, b = format_bytes(done), format_bytes(total)
    (av, au), (bv, bu) = a.rsplit(" ", 1), b.rsplit(" ", 1)
    return f"{av} / {b}" if au == bu else f"{a} / {b}"


def final_report(result, done_bytes):
    """(level, text) of the report line when the job ends."""
    r = result
    if r.error:
        return "ERROR", r.error
    if r.disk_full:
        return "ERROR", (
            f"Out of disk space: the bulk download stopped after {format_bytes(done_bytes)}. "
            "Free some space, then open Bulk Download again to continue."
        )
    if r.network_down:
        return "ERROR", r.network_down
    if r.cancelled:
        return "INFO", f"Cancelled after {format_bytes(done_bytes)}. Open Bulk Download again to resume."
    text = f"Bulk download finished: {format_bytes(r.bytes)}, {r.assets_done} asset{'' if r.assets_done == 1 else 's'}"
    notes = []
    if r.skipped_unknown:
        notes.append(f"{r.skipped_unknown} skipped because their sizes are unknown")
    if r.unsafe:
        notes.append(f"{r.unsafe} unsafe file name{'' if r.unsafe == 1 else 's'} refused")
    if r.failed:
        first = next(iter(r.failed.values()))
        n = len(r.failed)
        notes.append(f"{n} asset{'' if n == 1 else 's'} failed (first: {first})")
        return "WARNING", f"{text}, " + ", ".join(notes) + ". See the system console."
    return ("WARNING", f"{text}, " + ", ".join(notes)) if notes else ("INFO", text)


def new_job(state, lib_dir):
    """(job, record): the BulkDownloadJob for the dialog's selection, not started, and the job file's content for it.
    Main thread: reads Blender's executable and the SSL preference here so the worker never touches bpy."""
    entries, assets = ordered_selection(state)
    http_pool.refresh_verify()
    job = BulkDownloadJob(
        lib_dir, entries, assets, state.resolutions, bpy.app.binary_path, http_pool.get_session(), bulk_prepare.API_BASE
    )
    return job, bulk_remember.capture(state, bulk_job.RUNNING)


def final_record(record, result):
    """The job file's content once the run has ended: completed (failed assets listed) or interrupted."""
    interrupted = result.cancelled or bool(result.disk_full) or bool(result.network_down) or bool(result.error)
    return dict(
        record,
        state=bulk_job.INTERRUPTED if interrupted else bulk_job.COMPLETED,
        finished_at=time.time(),
        remaining_bytes=result.remaining_bytes if interrupted else 0,
        failed=list(result.failed),
    )


# --- Opening the dialog ---------------------------------------------------------------------------------------


def open_dialog(context, result):
    """Called by the prepare operator (main thread, from its timer) with a PrepareResult: fill the list from it, apply
    the remembered job and open the dialog."""
    lib_dir, error = library_dir(context)
    if error:
        return log.error(error)
    assets = getattr(result, "assets", None)
    if not assets:  # prepare caches the list it used
        try:
            assets = unwrap_asset_list(json.loads((lib_dir / "asset_list_cache.json").read_text()))
        except (OSError, ValueError):
            assets = {}
    state = context.window_manager.pha_props.bulk_download
    bulk_remember.begin(state, assets, result, bulk_job.load(lib_dir), library=str(lib_dir))
    try:
        read_space(lib_dir)
    except OSError:
        _space.update(free=None, drive=drive_name(lib_dir), lib=str(lib_dir))
    bpy.ops.pha.bulk_download("INVOKE_DEFAULT")


def _later(window, area, region, op, *args):
    """Run bpy.ops.pha.<op>('INVOKE_DEFAULT') from a timer with the window context that was captured in execute()."""

    def call():
        try:
            override = {k: v for k, v in (("window", window), ("area", area), ("region", region)) if v is not None}
            with bpy.context.temp_override(**override):
                getattr(bpy.ops.pha, op)("INVOKE_DEFAULT", *args)
        except Exception:
            log.exception(f"Could not run pha.{op}")
        return None

    bpy.app.timers.register(call, first_interval=0.01)


class PHA_OT_bulk_download(bpy.types.Operator):
    bl_idname = "pha.bulk_download"
    bl_label = "Bulk Download"
    bl_description = "Download the chosen resolutions of the selected assets in the background"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return live_jobs.idle(cls, context)

    def invoke(self, context, event):
        state = context.window_manager.pha_props.bulk_download
        if bulk_state.get_data(state) is None:  # nothing prepared: do that first (it opens this dialog when done)
            bpy.ops.pha.bulk_download_prepare("INVOKE_DEFAULT")
            return {"CANCELLED"}
        lib_dir, _ = library_dir(context)
        if lib_dir is not None and _space["lib"] != str(lib_dir):
            try:
                read_space(lib_dir)
            except OSError:
                pass
        scale = context.preferences.view.ui_scale or 1.0
        width = min(DIALOG_WIDTH, int(context.window.width / scale) - 40)
        return context.window_manager.invoke_props_dialog(self, width=width, title="Bulk Download", confirm_text="Download")

    def draw(self, context):
        layout = self.layout
        state = context.window_manager.pha_props.bulk_download
        bulk_banner.draw_banner(layout)
        bulk_common.draw_filters(layout, state)
        layout.separator()
        free = _space["free"]
        extra = f"{format_bytes(free)} free on {_space['drive']}" if free is not None else ""
        bulk_common.draw_list_block(layout, context, state, extra_right=extra, select_button=True)
        if free is not None:
            s = bulk_state.summary(state)
            if s.selected and not enough_space(free, s.bytes):
                row = layout.row()
                row.alert = True
                row.label(text=space_message(free, s.bytes, _space["drive"]), icon="ERROR")

    def execute(self, context):
        wm = context.window_manager
        state = wm.pha_props.bulk_download
        lib_dir, error = library_dir(context)
        if error:
            self.report({"ERROR"}, error)
            return {"CANCELLED"}
        why = refusal(state, bulk_state.summary(state), lib_dir)
        window, area, region = context.window, context.area, context.region
        if why:
            self.report({why[0]}, why[1])
            _later(window, area, region, "bulk_download")  # the dialog comes back at once, nothing lost
            return {"CANCELLED"}
        _later(window, area, region, "bulk_download_job")
        return {"FINISHED"}


class PHA_OT_bulk_download_job(bpy.types.Operator):
    bl_idname = "pha.bulk_download_job"
    bl_label = "Bulk download"
    bl_description = "Runs the bulk download in the background"
    bl_options = {"INTERNAL"}

    _timer = None
    _job = None
    _record = None
    _cancel_at = None

    @classmethod
    def poll(cls, context):
        return live_jobs.idle(cls, context)

    def _stop_timer(self, context):
        if self._timer is not None:
            live_jobs.remove_timer(context.window_manager, self._timer)
            self._timer = None

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        job = self._job
        cancelling = download_stream.user_cancel_requested() or job.event.is_set()  # the status bar's X (or cancel_all)
        if cancelling:
            job.stop()  # this job's own event: the only one this operator ever sets
        done, total, label = job.progress()
        props = context.window_manager.pha_props
        if total:
            props.progress_total = max(1.0, megabytes(total))  # the real figure, once the plan is known
        text = done_text(done, total) + (f" · {label}" if label else "")
        progress.update(context, megabytes(done), text)
        if cancelling and self._cancel_at is None:
            self._cancel_at = monotonic()
        if job.finished.is_set() or (cancelling and monotonic() - self._cancel_at > CANCEL_GRACE):
            return self._finish(context, done)
        return {"PASS_THROUGH"}

    def _finish(self, context, done):
        job = self._job
        self._stop_timer(context)
        progress.end(context)
        result = job.result
        if job.finished.is_set():
            if job.thread is not None:
                job.thread.join(0.5)  # it is on its way out: the next job may start at once
        else:  # a stream that would not stop in time: the thread ends by itself, and nothing new starts until it has
            result.cancelled = True
            job.stop()
        level, text = final_report(result, done)
        self.report({level}, text)
        log.info(text)
        try:
            bulk_job.save(job.lib_dir, final_record(self._record, result))
        except OSError as e:
            log.warning(f"Could not save the bulk download job: {e}")
        try:
            bpy.ops.asset.library_refresh()
        except RuntimeError:
            pass  # context has changed
        return {"CANCELLED"} if result.cancelled else {"FINISHED"}

    def cancel(self, context):
        """Blender ends the modal from outside: a file is loaded (File > Open or New) or Blender quits. (Unregistering the
        add-on frees the modal without calling this: __init__.unregister() cancels the jobs through utils/live_jobs.)
        The job stops at its next poll, the job file says "interrupted" with what was left, and the console says so."""
        job = self._job
        if job is not None:
            job.stop()
            if self._record is not None:
                done, total, _label = job.progress()
                job.result.cancelled = True
                try:
                    bulk_job.save(
                        job.lib_dir,
                        dict(
                            self._record,
                            state=bulk_job.INTERRUPTED,
                            finished_at=time.time(),
                            remaining_bytes=max(0, total - done),
                            failed=list(job.result.failed),
                        ),
                    )
                except OSError as e:
                    log.warning(f"Could not save the bulk download job: {e}")
            text = (
                "The bulk download was stopped because the file was changed or Blender is closing. "
                "Open Bulk Download again to resume."
            )
            log.warning(text)  # the system console
            try:
                self.report({"WARNING"}, text)  # and the status bar / Info editor, if the operator can still report
            except Exception as e:
                log.warning(f"(the Info editor report from cancel() was not possible: {type(e).__name__}: {e})")
        terminate_children()
        self._stop_timer(context)
        try:
            progress.end(context)
        except Exception:
            pass

    def execute(self, context):
        wm = context.window_manager
        state = wm.pha_props.bulk_download
        if live_jobs.busy():
            self.report({"WARNING"}, live_jobs.STILL_STOPPING)
            return {"CANCELLED"}
        lib_dir, error = library_dir(context)
        if error:
            self.report({"ERROR"}, error)
            return {"CANCELLED"}
        if not bulk_state.selected_slugs(state):
            self.report({"WARNING"}, "Nothing selected")
            return {"CANCELLED"}
        job, self._record = new_job(state, lib_dir)
        self._job = job
        try:
            bulk_job.save(lib_dir, self._record)
        except OSError as e:
            log.warning(f"Could not save the bulk download job: {e}")
        planned = bulk_state.summary(state).bytes
        progress.init(context, max(1.0, megabytes(planned)), word="Bulk downloading")
        job.start()
        self.report({"INFO"}, "Bulk download running in the background...")
        self._cancel_at = None
        self._timer = live_jobs.add_timer(wm, context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}


# --- Registration ---------------------------------------------------------------------------------------------

classes = (
    bulk_download_prepare.PHA_OT_bulk_download_prepare,
    bulk_download_reset.PHA_OT_bulk_download_reset,
    PHA_OT_bulk_download,
    PHA_OT_bulk_download_job,
)


_registered_list = False


def register():
    """Registers the list when nobody has (its property groups go onto wm.pha_props, so PHAProperties has to be registered
    already) and the four operators. Safe to call twice, and in either order with ui/prefs_bulk_delete.register()."""
    global _registered_list
    from ..ui import UL_bulk_assets

    if not hasattr(bpy.types, "PHA_UL_bulk_assets"):
        UL_bulk_assets.register()
        _registered_list = True
    for cls in classes:
        try:
            bpy.utils.register_class(cls)
        except ValueError as e:
            if "already registered" not in str(e):
                raise


def unregister():
    global _registered_list
    from ..ui import UL_bulk_assets

    download_stream.cancel_all()  # a running job stops with the add-on, and so do the Blenders it started
    terminate_children()
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:  # not registered
            pass
    if _registered_list:  # only what this module registered itself
        UL_bulk_assets.unregister()
        _registered_list = False
