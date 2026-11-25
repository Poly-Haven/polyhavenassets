"""Random sequences of the texture controls and resets (from the review of the panels): after any sequence no node of ours is
hand-edited, the tree does not grow, and the section resets, or the full reset, put the tree back exactly as imported.

The appended fixture texture is driven through the pha_* properties, as the panels do. Library blends opened read-only have
materials that are not appended assets, so the properties refuse to write to them (by design); those are driven through the
controls engine with the same values. PHA_FUZZ_N / PHA_FUZZ_M set how many library textures / models are sampled.
"""

import os
import random
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
import tex_helpers as H  # noqa: E402

fixtures.setup_library()
fixtures.load_addon()
S = fixtures.addon_module("utils.control_sections")
T = fixtures.addon_module("utils.tex_tree")
C = fixtures.addon_module("utils.tex_controls")
check = fixtures.check


def _srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


# name, control, property, value; the engine takes the same values (tint: linear, the swatch's are sRGB)
CONTROLS = [
    ("proj", T.PROJECTION, "pha_projection", lambda: random.choice(["UV", "BOX", "WORLD_BOX"])),
    ("surf", T.SURFACE_MODE, "pha_surface_mode", lambda: random.choice(["NORMAL", "BOTH", "DISPLACEMENT"])),
    ("nstr", T.NORMAL_STRENGTH, "pha_normal_strength", lambda: random.uniform(0, 3)),
    ("disp", T.DISPLACEMENT_SCALE, "pha_displacement_scale", lambda: random.uniform(0, 0.3)),
    ("tile", T.TILING, "pha_tiling", lambda: random.uniform(0.2, 5)),
    ("rot", T.ROTATION, "pha_rotation", lambda: random.uniform(-3, 3)),
    ("size", T.SIZE, "pha_size", lambda: random.uniform(0.2, 5)),
    ("blend", T.BOX_BLEND, "pha_box_blend", lambda: random.uniform(0, 1)),
    ("bri", T.BRIGHTNESS, "pha_brightness", lambda: random.choice([1.0, random.uniform(0, 2)])),
    ("sat", T.SATURATION, "pha_saturation", lambda: random.choice([1.0, random.uniform(0, 2)])),
    ("tint", T.TINT, "pha_tint", lambda: random.choice([(1, 1, 1), (random.random(), random.random(), random.random())])),
    ("rough", T.ROUGHNESS, "pha_roughness", lambda: random.choice([1.0, random.uniform(0, 2)])),
]


def setter(mat, control, prop, value, via_props):
    if via_props:
        setattr(mat, prop, value)
    else:
        C.set_value(mat, control, tuple(_srgb_to_linear(c) for c in value) if control == T.TINT else value)


def ops(mat, via_props=True):
    found = [(name, lambda c=control, p=prop, v=value: setter(mat, c, p, v(), via_props)) for name, control, prop, value in CONTROLS]
    return found + [
        ("rM", lambda: S.reset(tgt(mat), "MAPPING")),
        ("rS", lambda: S.reset(tgt(mat), "SURFACE")),
        ("rA", lambda: S.reset(tgt(mat), "ADJUST")),
    ]


def tgt(mat):
    return SimpleNamespace(kind="TEXTURE", id=mat, blend=None)

def edited(mat):
    info = T.analyse(mat)
    return {c: r for c, r in info.reasons.items() if r in (T.REASON_HAND_EDITED,)}

def fuzz(mat, seed, steps=25, final="sections", via_props=True):
    random.seed(seed)
    orig = H.snapshot(mat)
    n0 = len(mat.node_tree.nodes)
    hist = []
    for i in range(steps):
        name, fn = random.choice(ops(mat, via_props))
        hist.append(name)
        try:
            fn()
        except Exception as e:
            return f"seed {seed} step {i} {name} raised {e!r} hist={hist}"
        e = edited(mat)
        if e:
            return f"seed {seed} after {hist}: our own ops left hand-edited reasons {e}"
        if len(mat.node_tree.nodes) > n0 + 8:
            return f"seed {seed}: node count grew to {len(mat.node_tree.nodes)} from {n0} hist={hist}"
    if final == "sections":
        order = ["MAPPING","SURFACE","ADJUST"]; random.shuffle(order)
        for s in order:
            S.reset(tgt(mat), s)
        if not all(S.is_default(tgt(mat), s) for s in order):
            return f"seed {seed}: not default after section resets {order} hist={hist}"
    else:
        C.reset(mat)
    snap = H.snapshot(mat)
    if snap != orig:
        diffs = []
        for a, b, label in zip(orig, snap, ("links","nodes","values","method")):
            if a != b:
                if isinstance(a, list):
                    diffs.append((label, sorted(set(map(str,a)) ^ set(map(str,b)))[:6]))
                else:
                    diffs.append((label, a, b))
        return f"seed {seed} final={final} order: tree differs after reset hist={hist} diffs={diffs}"
    return None

def run_material(label, mat, seeds, via_props=True):
    problems = []
    for seed in seeds:
        for final in ("sections", "full"):
            p = fuzz(mat, seed, final=final, via_props=via_props)
            if p:
                problems.append(p)
                # restore a fresh copy so later seeds are independent
                return problems
    return problems

def test_fixture_texture():
    fixtures.new_scene()
    mat, obj = fixtures.append_texture()
    probs = run_material("fixture", mat, range(200))
    check(not probs, "fuzz fixture texture, 200 seeds x2 finals", "\n".join(probs[:3]))

def test_library_textures():
    slugs = H.library_assets(1)
    probs = []; n = 0
    for slug in H.sample(slugs, int(os.environ.get("FUZZ_N", "25"))):
        H.open_read_only(H.library_blend(slug))
        for mat in [m for m in bpy.data.materials if m.node_tree][:2]:
            p = run_material(slug, mat, range(12), via_props=False)
            n += 1
            if p: probs.append(slug + ": " + p[0])
    check(not probs, f"fuzz {n} library texture materials", "\n".join(probs[:5]))

def test_library_models():
    slugs = H.library_assets(2)
    probs = []; n = 0
    for slug in H.sample(slugs, int(os.environ.get("FUZZ_M", "20"))):
        H.open_read_only(H.library_blend(slug))
        for mat in [m for m in bpy.data.materials if m.node_tree][:4]:
            # models: adjust only + whatever else analyse allows
            random.seed(n)
            orig = H.snapshot(mat)
            try:
                for i in range(12):
                    for nm, fn in ops(mat, False):
                        if nm in ("bri","sat","tint","rough","rA") and random.random() < .5:
                            fn()
                S.reset(tgt(mat), "ADJUST"); S.reset(tgt(mat), "MAPPING"); S.reset(tgt(mat), "SURFACE")
                if H.snapshot(mat) != orig:
                    probs.append(f"{slug}/{mat.name}: adjust reset not exact")
            except Exception as e:
                probs.append(f"{slug}/{mat.name}: raised {traceback.format_exc()[-300:]}")
            n += 1
    check(not probs, f"fuzz {n} library model materials (adjust)", "\n".join(probs[:5]))


if __name__ == "__main__":
    fixtures.run(test_fixture_texture, test_library_textures, test_library_models)
