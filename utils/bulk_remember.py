"""The remembered Bulk Download job and the dialog's state (needs bpy through bulk_state; the file side is bulk_job).

begin() is what opens the dialog's state: fills the list, applies the remembered job (or the defaults) and works out
the banner. capture() turns the state back into a job for bulk_job.save(). reset() is "Start Over".
"""

import time

from .. import ephemeral
from . import bulk_job, bulk_state

DEFAULT_SETTINGS = dict(
    resolutions=bulk_state.DEFAULT_RESOLUTIONS,
    type_filter="ALL",
    catalog_filter="ALL",
    search="",
    hide_complete=False,
    include_new=True,
    sort_by="NAME",
    sort_reverse=False,
)


def settings_of(job):
    """apply_settings() keywords for a job (a normalized one, see bulk_job.normalize)."""
    return dict(
        resolutions=job["resolutions"],
        type_filter=job["filters"]["type"],
        catalog_filter=job["filters"]["catalog"],
        search=job["filters"]["search"],
        hide_complete=job["filters"]["hide_complete"],
        include_new=job["include_new"],
        sort_by=job["sort"]["by"],
        sort_reverse=job["sort"]["reverse"],
    )


def begin(state, assets, result, job, now=None, library=None):
    """Fill the state from a prepare result and apply the remembered job, or the defaults when there is none.

    The selection is the job's slugs that still exist (the rest are dropped silently), plus, when the job says so,
    the assets that match its filters and appeared since. Sets ephemeral.bulk_banner. Returns (kind, text) of the banner or None.

    The job file is applied once per library per Blender session (spec 5.1: in-memory state survives until Blender restarts).
    When the state already holds this library's list, opening the dialog again keeps what the user chose (selection, filters,
    sort, resolutions, "include new") and only refreshes the sizes and the on-disk columns; the banner is worked out again from
    the job file and the kept selection. `library` names the library (None: always apply the job, as before)."""
    now = now if now is not None else time.time()
    keep = library is not None and state.library == library and bulk_state.get_data(state) is not None
    if keep:
        selected = [s for s in bulk_state.selected_slugs(state) if s in assets]
        bulk_state.fill(state, assets, result.entries, result.disk, mode="DOWNLOAD", selected=selected)
        banner = None
        if job:
            new = bulk_job.new_since(job, assets)
            updated = bulk_job.updated_since(job, assets)
            banner = bulk_job.banner(job, now, bulk_state.summary(state).bytes, len(new), len(updated))
        ephemeral.bulk_banner = {"kind": banner[0], "text": banner[1]} if banner else None
        return banner
    if library is not None:
        state.library = library
    bulk_state.apply_settings(state, **(settings_of(job) if job else DEFAULT_SETTINGS))
    selected, new, updated = [], [], []
    if job:
        selected = [s for s in job["selected"] if s in assets]
        new = bulk_job.new_since(job, assets)
        updated = bulk_job.updated_since(job, assets)
        if job["include_new"]:
            selected += new
    bulk_state.fill(state, assets, result.entries, result.disk, mode="DOWNLOAD", selected=selected)
    banner = None
    if job:
        left = bulk_state.summary(state).bytes
        banner = bulk_job.banner(job, now, left, len(new), len(updated))
    ephemeral.bulk_banner = {"kind": banner[0], "text": banner[1]} if banner else None
    return banner


def capture(state, job_state, now=None, **extra):
    """The dialog's current choices as a job dict (every selected row, including ones the filters hide)."""
    d = bulk_state.get_data(state)
    selected = bulk_state.selected_slugs(state)
    hashes = {}
    if d is not None:
        wanted = set(selected)
        hashes = {e.slug: e.files_hash for e in d.entries if e.slug in wanted and e.files_hash}
    return bulk_job.make_job(
        job_state,
        state.resolutions,
        {
            "type": state.type_filter,
            "catalog": state.catalog_filter,
            "search": state.search,
            "hide_complete": state.hide_complete,
        },
        {"by": state.sort_by, "reverse": state.sort_reverse},
        selected,
        state.include_new,
        d.slugs if d is not None else [],
        hashes,
        now=now,
        **extra,
    )


def reset(state):
    """Start Over: defaults for everything and nothing selected. Deletes no file (neither downloads nor the job file)."""
    bulk_state.apply_settings(state, **DEFAULT_SETTINGS)
    bulk_state.set_selected(state, [])
    ephemeral.bulk_banner = None
