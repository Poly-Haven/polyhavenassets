"""The three Properties-editor panel families: poll and draw run without errors for each asset type, and draw the
same controls in the same order as before the shared draw function (WP1).

Everything outside the new control sections stays as recorded in baseline_draws.json: header, info, ordering, and
the legacy buttons. The sections that were filled in since (HDRI Adjust, texture Mapping / Surface / Adjust, model Adjust) are
replaced here by the stubs they started as, so the recorded baseline still applies; their own output is tested in
test_ui_sections.py.

Set env PHA_DUMP_DRAWS=<file> to also write every recorded draw as JSON (used to diff against an older checkout).
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
from fixtures import check, draw_panel  # noqa: E402

DUMP = {}


def legacy_hdri_section(layout, context, target, location):
    pass


def legacy_texture_sections(layout, context, target, location):
    row = layout.row()
    row.operator("pha.tex_scale_fix", icon="CON_SIZELIMIT")
    row.operator("pha.tex_displacement_setup", icon="MOD_DISPLACE")


def legacy_model_sections(layout, context, target, location):
    if location == "PROPERTIES" or target.instance is not None:
        layout.operator("object.duplicates_make_real", text="Edit Asset", icon="GREASEPENCIL")


def setup():
    fixtures.setup_library()
    fixtures.load_addon()
    fixtures.new_scene()
    panel = fixtures.addon_module("ui.asset_panel")
    panel.draw_hdri_section = legacy_hdri_section
    panel.draw_texture_sections = legacy_texture_sections
    panel.draw_model_sections = legacy_model_sections


def ops(layout):
    return [e[1] for e in layout.summary() if e[0] == "operator"]


def menus(layout):
    return [(e[1], dict(e[2:]).get("text")) for e in layout.summary() if e[0] == "menu"]


def labels(layout):
    found = []
    for e in layout.summary():
        if e[0] == "label":
            found.append(dict(x for x in e[1:] if isinstance(x, tuple)).get("text"))
    return found


def plain(summary):
    """JSON-safe: anything that is not text or a number (property owners, IDs) is reduced to its type name."""
    out = []
    for entry in summary:
        out.append([x if isinstance(x, (str, int, float, bool, type(None))) else type(x).__name__ if not isinstance(x, tuple) else list(x) for x in entry])
    return out


def record(name, result):
    if result is None:
        DUMP[name] = None
        return
    header, body = result
    DUMP[name] = {"header": plain(header.summary()), "body": plain(body.summary())}


def record_progress(name, panel_class, **members):
    """The header while a download is running (progress bar and cancel button instead of the menus)."""
    props = bpy.context.window_manager.pha_props
    props.progress_total, props.progress_percent, props.progress_word = 10, 40, "Downloading"
    try:
        result = draw_panel(panel_class, **members)
        record(name, result)
        check(result is not None and not menus(result[0]) and "pha.cancel_download" in ops(result[0]), f"{name}: header shows progress, no menus", str(result and result[0].summary()))
    finally:
        props.progress_total = 0


INFO_OPS = ["wm.url_open", "wm.url_open", "wm.url_open"]  # View on polyhaven.com, Support us! (+ sponsors / GPS)


def test_hdri_panel():
    setup()
    world = fixtures.append_hdri()
    result = draw_panel("PHA_PT_asset_hdri", world=world)
    record("hdri", result)
    record_progress("hdri_progress", "PHA_PT_asset_hdri", world=world)
    check(result is not None, "HDRI panel polls true for an HDRI world")
    header, body = result
    check(fixtures.HDRI in labels(header), "HDRI header shows the slug, without a prefix")
    check(menus(header) == [("PHA_MT_resolution_switch_hdri", "1K")], "HDRI header has the resolution menu", str(menus(header)))
    check([o for o in ops(body) if o != "wm.url_open"] == [], "HDRI body has no controls yet, only the info box")
    check(any("Author" in str(x) for x in labels(body)), "HDRI body draws the info box")
    world["res"] = "4k"
    check(menus(draw_panel("PHA_PT_asset_hdri", world=world)[0])[0][1] == "4K", "HDRI header shows the stored resolution")

    plain = bpy.data.worlds.new("plain")
    check(draw_panel("PHA_PT_asset_hdri", world=plain) is None, "HDRI panel is hidden for a plain world")
    check(draw_panel("PHA_PT_asset_hdri", world=None) is None, "HDRI panel is hidden with no world")


def test_texture_panels():
    setup()
    material, plane = fixtures.append_texture()
    for cls in ("PHA_PT_asset_texture_eevee", "PHA_PT_asset_texture_cycles"):
        result = draw_panel(cls, material=material, object=plane)
        record(cls, result)
        record_progress(cls + "_progress", cls, material=material, object=plane)
        check(result is not None, f"{cls} polls true for a texture")
        header, body = result
        check(menus(header) == [("PHA_MT_resolution_switch_texture", "1K")], f"{cls} header menu", str(menus(header)))
        check(ops(body)[:3] == ["wm.url_open"] * 3 and ops(body)[3:5] == ["pha.tex_scale_fix", "pha.tex_displacement_setup"], f"{cls} info buttons, then the texture buttons", str(ops(body)))
        check(draw_panel(cls, material=None) is None, f"{cls} hidden with no material")
        check(draw_panel(cls, material=bpy.data.materials.new("plain")) is None, f"{cls} hidden for a plain material")
    # A model's material does not get the texture panel
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI)
    real = fixtures.make_real(empty)
    mat = next(o.active_material for o in real if o.type == "MESH" and o.active_material)
    check(draw_panel("PHA_PT_asset_texture_cycles", material=mat) is None, "texture panel hidden for a model's material")


def test_model_panels():
    setup()
    col, empty = fixtures.append_model(fixtures.MODEL_LOD, collection="flower_gazania_LOD0")
    result = draw_panel("PHA_PT_asset_model", object=empty)
    record("model_lod", result)
    record_progress("model_lod_progress", "PHA_PT_asset_model", object=empty)
    check(result is not None, "model panel polls true for an instance of one of our collections")
    header, body = result
    check(
        menus(header) == [("PHA_MT_lod_switch", "LOD0"), ("PHA_MT_resolution_switch_model", "1K")],
        "model header has LOD and resolution menus",
        str(menus(header)),
    )
    check(ops(body) == ["wm.url_open"] * 3 + ["object.duplicates_make_real"], "model body: the info buttons, then Edit Asset", str(ops(body)))

    col2, empty2 = fixtures.append_model(fixtures.MODEL)
    result = draw_panel("PHA_PT_asset_model", object=empty2)
    record("model_nolod", result)
    check(menus(result[0]) == [("PHA_MT_resolution_switch_model", "1K")], "model without LODs has no LOD menu", str(menus(result[0])))

    # The crash the spec mentions: poll with no active object raised AttributeError
    check(draw_panel("PHA_PT_asset_model", object=None) is None, "model poll with no object is False, not an error")

    obj = bpy.data.objects.new("plain", None)
    check(draw_panel("PHA_PT_asset_model", object=obj) is None, "model panel hidden for an empty that instances nothing")

    # Material tab, model made real
    col3, empty3 = fixtures.append_model(fixtures.MODEL_MULTI)
    real = fixtures.make_real(empty3)
    mat = next(o.active_material for o in real if o.type == "MESH" and o.active_material)
    for cls in ("PHA_PT_asset_model_eevee", "PHA_PT_asset_model_cycles"):
        result = draw_panel(cls, material=mat, object=real[0])
        record(cls, result)
        record_progress(cls + "_progress", cls, material=mat, object=real[0])
        check(result is not None, f"{cls} polls true for a made-real model's material")
        header, body = result
        check(menus(header) == [("PHA_MT_resolution_switch_texture", "1K")], f"{cls} header menu", str(menus(header)))
        check(ops(body) == ["wm.url_open"] * 3 + ["object.duplicates_make_real"], f"{cls} body as today", str(ops(body)))
        check(draw_panel(cls, material=None) is None, f"{cls} hidden with no material")
    tex_material, _ = fixtures.append_texture()
    check(draw_panel("PHA_PT_asset_model_cycles", material=tex_material) is None, "model panel hidden for a texture")


def test_context_pointers_set():
    """The header and body tell their menus and operators which asset they belong to."""
    setup()
    world = fixtures.append_hdri()
    header, body = draw_panel("PHA_PT_asset_hdri", world=world)
    pointers = [(a[0], a[1]) for n, a, k in header.log if n == "context_pointer_set"]
    check(pointers == [("pha_target_id", world)], "header sets pha_target_id", str(pointers))
    pointers = [(a[0], a[1]) for n, a, k in body.log if n == "context_pointer_set"]
    check(pointers == [("pha_target_id", world)], "body sets pha_target_id", str(pointers))


def test_parity_with_baseline():
    """The draw calls are the same as those recorded in tests/baseline_draws.json: the panel code from before the
    control sections were added, re-recorded when its layout was changed on purpose (Info first, no box around it,
    the slug alone in the header). Regenerate with PHA_DUMP_DRAWS=<file> and review the diff before committing."""
    baseline = json.loads((Path(__file__).resolve().parent / "baseline_draws.json").read_text())
    check(set(baseline) == set(DUMP), "same panels recorded as in the baseline", f"{sorted(set(baseline) ^ set(DUMP))}")
    for name, expected in baseline.items():
        check(plain_roundtrip(DUMP.get(name)) == expected, f"{name}: draw calls identical to the baseline")


def plain_roundtrip(value):
    return json.loads(json.dumps(value, default=str))


def finish_and_dump():
    path = os.environ.get("PHA_DUMP_DRAWS")
    if path:
        Path(path).write_text(json.dumps(DUMP, indent=1, default=str))


if __name__ == "__main__":
    import atexit

    atexit.register(finish_and_dump)
    fixtures.run(test_hdri_panel, test_texture_panels, test_model_panels, test_context_pointers_set, test_parity_with_baseline)
