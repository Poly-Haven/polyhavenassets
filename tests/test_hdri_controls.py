"""utils/hdri_controls.py: group upgrade, lazy upgrade through set_value, reset, mirror renders, fresh builds (WP3)."""

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
import hdri_render  # noqa: E402
from fixtures import check  # noqa: E402

SCRATCH = fixtures.WORK / "hdri_controls"


def hc():
    return fixtures.addon_module("utils.hdri_controls")


def setup():
    fixtures.setup_library()
    fixtures.load_addon()
    fixtures.new_scene()
    for group in list(bpy.data.node_groups):
        bpy.data.node_groups.remove(group)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    return hc()


def input_names(group):
    return [i.name for i in group.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "INPUT"]


def structure(group):
    return len(group.nodes), len(group.links), input_names(group)


ALL_INPUTS = ["Rotation", "Strength (EVs)", "Warmth", "Tint", "Gamma", "Saturation", "Mirror"]


def test_upgrade_keeps_values_sets_defaults():
    h = setup()
    w1 = fixtures.append_hdri()
    w2 = w1.copy()  # shares the node group with w1
    w2.name = "second"
    material = bpy.data.materials.new("uses_group")
    material.use_nodes = True
    inst3 = material.node_tree.nodes.new("ShaderNodeGroup")
    group = h.find_group(w1)
    inst3.node_tree = group
    n1, n2 = h.find_group_node(w1), h.find_group_node(w2)
    check(n1.node_tree == n2.node_tree == group, "fixture: the two worlds share one group")
    n1.inputs["Rotation"].default_value = 45.0
    n1.inputs["Warmth"].default_value = 12.0
    n2.inputs["Rotation"].default_value = -30.0
    n2.inputs["Tint"].default_value = 7.0
    inst3.inputs["Strength (EVs)"].default_value = 1.5

    check(not h.is_upgraded(w1), "fresh appended world is not upgraded")
    check(
        h.get_value(w1, h.GAMMA) == 1.0 and h.get_value(w1, h.SATURATION) == 1.0 and h.get_value(w1, h.MIRROR) is False,
        "getters read defaults before the upgrade",
    )
    check(input_names(group) == ALL_INPUTS[:4], "getters wrote nothing", str(input_names(group)))

    check(h.upgrade_group(group) is True, "upgrade_group succeeds")
    check(input_names(group) == ALL_INPUTS, "new inputs come after Tint", str(input_names(group)))
    check(group.get("ph_hdri_version") == 2 and h.is_upgraded(w1) and h.is_upgraded(w2), "version marker set")
    for label, inst in (("world 1", n1), ("world 2", n2), ("material", inst3)):
        values = (inst.inputs["Gamma"].default_value, inst.inputs["Saturation"].default_value, inst.inputs["Mirror"].default_value)
        check(values == (1.0, 1.0, False), f"{label}: new inputs have their defaults", str(values))
    check(n1.inputs["Rotation"].default_value == 45.0 and n1.inputs["Warmth"].default_value == 12.0, "world 1: old values kept")
    check(n2.inputs["Rotation"].default_value == -30.0 and n2.inputs["Tint"].default_value == 7.0, "world 2: old values kept")
    check(inst3.inputs["Strength (EVs)"].default_value == 1.5, "material instance: old value kept")
    ranges = {i.name: (i.min_value, i.max_value) for i in group.interface.items_tree if i.item_type == "SOCKET" and i.name in ("Gamma", "Saturation")}
    check(abs(ranges["Gamma"][0] - 0.01) < 1e-6 and ranges["Gamma"][1] == 10.0 and ranges["Saturation"] == (0.0, 10.0), "interface ranges", str(ranges))
    tagged = {n["ph_ctrl"] for n in group.nodes if "ph_ctrl" in n}
    check(tagged == {"gamma", "saturation", "mirror_math", "mirror_xyz", "mirror_flip"}, "injected nodes are tagged", str(tagged))


def test_idempotent():
    h = setup()
    world = fixtures.append_hdri()
    group = h.find_group(world)
    h.upgrade_group(group)
    node = h.find_group_node(world)
    node.inputs["Gamma"].default_value = 2.0
    node.inputs["Mirror"].default_value = True
    before = structure(group)
    check(h.upgrade_group(group) is True, "second upgrade succeeds")
    check(structure(group) == before, "second upgrade adds nothing", f"{before} -> {structure(group)}")
    check(node.inputs["Gamma"].default_value == 2.0 and node.inputs["Mirror"].default_value is True, "second upgrade keeps user values")
    check(h.upgrade_world(world) is True and structure(group) == before, "upgrade_world is idempotent too")
    check(group["ph_hdri_version"] == 2, "version stays 2")


def test_lazy_upgrade_and_reset():
    h = setup()
    world = fixtures.append_hdri()
    check(h.set_value(world, h.ROTATION, 33.0) is True and h.get_value(world, h.ROTATION) == 33.0, "old control writes without upgrading")
    check(not h.is_upgraded(world), "changing an old control does not upgrade")
    check(h.set_value(world, h.GAMMA, 2.0) is True, "changing a new control succeeds")
    check(h.is_upgraded(world) and h.get_value(world, h.GAMMA) == 2.0, "first change of a new control upgrades the group")
    check(h.get_value(world, h.ROTATION) == 33.0, "upgrade kept the rotation")
    check(h.set_value(world, h.GAMMA, 99.0) and h.get_value(world, h.GAMMA) == 10.0, "values clamp to the range")
    check(h.set_value(world, h.GAMMA, 0.0) and abs(h.get_value(world, h.GAMMA) - 0.01) < 1e-6, "gamma never reaches zero")
    h.set_value(world, h.MIRROR, True)
    h.set_value(world, h.SATURATION, 0.5)
    h.set_value(world, h.WARMTH, -20)
    check(h.get_value(world, h.MIRROR) is True and not h.is_default(world), "mirror on, world not at defaults")
    check(h.reset(world) is True, "reset succeeds")
    check(all(h.get_value(world, n) == h.DEFAULTS[n] for n in h.CONTROLS) and h.is_default(world), "reset restores all seven defaults")
    other = bpy.data.worlds.new("not_ours")
    check(h.find_group(other) is None and h.set_value(other, h.GAMMA, 2.0) is False and h.reset(other) is False, "a world without our group is refused")
    check(h.get_value(other, h.GAMMA) == 1.0, "getter on a foreign world reads defaults")
    check(h.find_group(None) is None and h.check_editable(None)[0] is False, "None is handled")


def test_reset_does_not_upgrade():
    h = setup()
    world = fixtures.append_hdri()
    h.set_value(world, h.TINT, 40.0)
    check(h.reset(world) and h.get_value(world, h.TINT) == 0.0, "reset on an old world resets the old inputs")
    check(not h.is_upgraded(world), "reset does not upgrade an old world")


def test_linked_world_refused():
    h = setup()
    blend = fixtures.asset_dir(fixtures.HDRI) / f"{fixtures.HDRI}.blend"
    with bpy.data.libraries.load(str(blend), link=True) as (src, dst):
        dst.worlds = [fixtures.HDRI]
    world = bpy.data.worlds[fixtures.HDRI]
    group = h.find_group(world)
    check(world.library is not None and group is not None and group.library is not None, "fixture: world and group are linked")
    before = structure(group)
    ok, reason = h.check_editable(world)
    check(not ok and "Linked" in reason, "check_editable explains a linked world", reason)
    check(h.set_value(world, h.GAMMA, 2.0) is False, "set_value refuses a new control")
    check(h.set_value(world, h.ROTATION, 10.0) is False, "set_value refuses an old control")
    check(h.reset(world) is False and h.upgrade_world(world) is False and h.upgrade_group(group) is False, "reset and upgrade refuse")
    check(structure(group) == before and not h.is_upgraded(world), "linked group unchanged")
    check(h.get_value(world, h.GAMMA) == 1.0, "getters still work on linked data")
    # A local world holding a linked group is refused as well
    local = bpy.data.worlds.new("local")
    local.use_nodes = True
    node = local.node_tree.nodes.new("ShaderNodeGroup")
    node.node_tree = group
    check(h.check_editable(local)[0] is False and h.set_value(local, h.GAMMA, 2.0) is False, "local world with a linked group is refused")


def test_unrecognised_group_refused():
    h = setup()
    world = fixtures.append_hdri()
    group = h.find_group(world)
    for link in list(group.links):
        if link.to_node.type == "BACKGROUND" and link.to_socket.name == "Color":
            group.links.remove(link)
    before = structure(group)
    check(h.upgrade_group(group) is False and structure(group) == before, "a group missing its colour link is not touched")
    check(h.set_value(world, h.GAMMA, 2.0) is False, "so the new controls stay unavailable")


def make_render_world(h, env_image):
    """Append the HDRI and swap its image for the coordinate-encoded one."""
    world = fixtures.append_hdri()
    group = h.find_group(world)
    img = bpy.data.images.load(env_image)
    img.colorspace_settings.name = "Non-Color"
    for n in group.nodes:
        if n.type == "TEX_ENVIRONMENT":
            n.image = img
    return world


def test_mirror_renders():
    h = setup()
    env = hdri_render.make_env_image(SCRATCH / "env_uv.exr")
    w, ht = hdri_render.W, hdri_render.H
    centre, mid = w // 2, ht // 2 * w + w // 2
    for label, engine in hdri_render.engines():
        fixtures.new_scene()
        world = make_render_world(h, env)
        base_off = base_on = None
        try:
            for rotation in (0.0, 40.0, -75.0) if engine == "CYCLES" else (0.0, 20.0, -30.0):  # EEVEE's lens sees less
                h.set_value(world, h.ROTATION, rotation)
                h.set_value(world, h.MIRROR, False)
                off = hdri_render.render(engine, SCRATCH / f"{label}_off.exr")
                h.set_value(world, h.MIRROR, True)
                on = hdri_render.render(engine, SCRATCH / f"{label}_on.exr")
                check(hdri_render.max_diff(off, on) > 0.2, f"{label} rot {rotation}: mirror changes the image")
                # The HDR's own centre appears at the same place with and without Mirror, at every rotation
                x_off, x_on = hdri_render.image_centre_x(off), hdri_render.image_centre_x(on)
                check(x_off is not None and x_on is not None and abs(x_off - x_on) < 0.25, f"{label} rot {rotation}: image centre stays put", f"{x_off} vs {x_on}")
                if rotation == 0.0:
                    # Camera looks at the HDR's centre: the mirrored render is the unmirrored one flipped about its centre column
                    d_centre = hdri_render.max_diff(hdri_render.column(off, centre), hdri_render.column(on, centre))
                    check(d_centre < 0.02, f"{label} rot 0: centre column is identical", f"max diff {d_centre:.4f}")
                    flipped = [on[y * w + (w - 1 - x)] for y in range(ht) for x in range(w)]
                    d_flip = hdri_render.max_diff(off, flipped)
                    check(d_flip < 0.03, f"{label} rot 0: mirrored render is the unmirrored one flipped", f"max diff {d_flip:.4f}")
                    base_off, base_on = x_off, x_on
                elif x_off is not None and x_on is not None and base_off is not None:
                    # Rotation turns the image the same way, by the same amount, with Mirror on
                    check(abs(x_off - base_off) > 3, f"{label} rot {rotation}: rotation moves the image", f"{base_off} -> {x_off}")
                    check(abs((x_on - base_on) - (x_off - base_off)) < 0.5, f"{label} rot {rotation}: rotation direction is the same with mirror on", f"off {x_off - base_off:+.2f} px, on {x_on - base_on:+.2f} px")
        except RuntimeError as e:
            if label == "eevee":
                fixtures.skip(f"{label} mirror render", repr(e))
            else:
                raise


def test_gamma_saturation_renders():
    h = setup()
    env = hdri_render.make_env_image(SCRATCH / "env_uv.exr")
    world = make_render_world(h, env)
    mid = hdri_render.H // 2 * hdri_render.W + hdri_render.W // 2
    base = hdri_render.render("CYCLES", SCRATCH / "gs_base.exr")
    h.set_value(world, h.GAMMA, 2.0)
    gamma = hdri_render.render("CYCLES", SCRATCH / "gs_gamma.exr")
    expect = base[mid][0] ** 2
    check(abs(gamma[mid][0] - expect) < 0.01, "gamma 2 squares the pixel", f"{gamma[mid][0]} vs {expect}")
    h.set_value(world, h.GAMMA, 1.0)
    same = hdri_render.render("CYCLES", SCRATCH / "gs_same.exr")
    check(hdri_render.max_diff(base, same) < 1e-3, "upgraded group at defaults renders exactly like the old one", f"{hdri_render.max_diff(base, same)}")
    h.set_value(world, h.SATURATION, 0.0)
    grey = hdri_render.render("CYCLES", SCRATCH / "gs_grey.exr")
    check(all(abs(r - g) < 1e-3 and abs(g - b) < 1e-3 for r, g, b in grey), "saturation 0 gives grey")


def test_fresh_build_has_new_inputs():
    h = setup()
    work = SCRATCH / "build"
    work.mkdir(parents=True, exist_ok=True)
    src = fixtures.asset_dir(fixtures.HDRI)
    hdr = work / "built_test_1k.hdr"
    out = work / "built_test.blend"
    if out.exists():
        out.unlink()
    hdr.write_bytes((src / f"{fixtures.HDRI}_1k.hdr").read_bytes())
    thumb = work / "thumbnail.webp"
    thumb.write_bytes((src / "thumbnail.webp").read_bytes())
    repo = fixtures.REPO
    proc = subprocess.run(
        [
            bpy.app.binary_path,
            "--background",
            str(repo / "utils" / "hdri_template.blend"),
            "--factory-startup",
            "--python",
            str(repo / "utils" / "make_blend.py"),
            "--",
            "built_test",
            "0",
            str(thumb),
            "Test",
            "outdoor",
            "test",
            "NONE",
            str(hdr),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    check(out.exists(), "make_blend wrote the blend", proc.stdout[-1500:] + proc.stderr[-1500:])
    check("WARN: Could not add" not in proc.stdout, "make_blend upgrade did not warn")
    with bpy.data.libraries.load(str(out), link=False) as (src_data, dst_data):
        dst_data.worlds = ["built_test"]
    world = bpy.data.worlds["built_test"]
    group = h.find_group(world)
    check(group is not None and group.name == "built_test", "built world has a group named after the slug")
    check(input_names(group) == ALL_INPUTS, "built group has the new inputs", str(input_names(group)))
    node = h.find_group_node(world)
    values = (node.inputs["Gamma"].default_value, node.inputs["Saturation"].default_value, node.inputs["Mirror"].default_value)
    check(values == (1.0, 1.0, False), "built world's new inputs are at their defaults", str(values))
    check(group.get("ph_hdri_version") == 2 and h.is_upgraded(world), "built group is marked upgraded")
    env = next(n for n in group.nodes if n.type == "TEX_ENVIRONMENT")
    check(env.image is not None and env.image.name.startswith("built_test_1k"), "built group still has its HDR assigned")
    check(world.asset_data is not None, "built world is still an asset")


def test_addon_disabled_renders_same():
    h = setup()
    env = hdri_render.make_env_image(SCRATCH / "env_uv.exr")
    world = make_render_world(h, env)
    h.set_value(world, h.ROTATION, 25.0)
    h.set_value(world, h.STRENGTH, 0.5)
    for label, engine in hdri_render.engines():
        try:
            before = hdri_render.render(engine, SCRATCH / f"dis_{label}_before.exr")
        except RuntimeError as e:
            fixtures.skip(f"{label} add-on-disabled render", repr(e))
            continue
        h.upgrade_world(world)
        blend = SCRATCH / "upgraded_world.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(blend), copy=True, relative_remap=False, compress=False)
        out_json = SCRATCH / f"dis_{label}.json"
        if out_json.exists():
            out_json.unlink()
        proc = subprocess.run(
            [
                bpy.app.binary_path,
                "-b",
                "--factory-startup",
                str(blend),
                "--python",
                str(Path(__file__).with_name("hdri_render_helper.py")),
                "--",
                engine,
                str(SCRATCH / f"dis_{label}_after.exr"),
                str(out_json),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        check(out_json.exists(), f"{label}: helper rendered the upgraded file", proc.stdout[-1500:] + proc.stderr[-1500:])
        if not out_json.exists():
            continue
        result = json.loads(out_json.read_text())
        after = [tuple(p) for p in result["pixels"]]
        check(result["addon_loaded"] is False, f"{label}: add-on really not loaded in the helper")
        d = hdri_render.max_diff(before, after)
        check(d < 1e-3, f"{label}: upgraded file renders the same with the add-on disabled", f"max diff {d}")


if __name__ == "__main__":
    fixtures.run(
        test_upgrade_keeps_values_sets_defaults,
        test_idempotent,
        test_lazy_upgrade_and_reset,
        test_reset_does_not_upgrade,
        test_linked_world_refused,
        test_unrecognised_group_refused,
        test_mirror_renders,
        test_gamma_saturation_renders,
        test_fresh_build_has_new_inputs,
        test_addon_disabled_renders_same,
    )
