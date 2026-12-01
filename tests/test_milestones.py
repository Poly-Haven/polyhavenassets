"""The funding milestone ring of the asset browser sidebar: which data draws nothing (utils/milestones.py), the pixels
of the ring (utils/milestone_ring.py), its preview (icons.py), the fetch operator's hand-over, and the sidebar's draw
calls.

Offline: the /milestones request is replaced here. What it looks like on screen is tests/gui_milestones.py.
"""

import copy
import logging
import math
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import numpy as np  # noqa: E402
import requests  # noqa: E402
import fixtures  # noqa: E402
from fixtures import PanelProxy, check  # noqa: E402
from test_support_box import Rec  # noqa: E402

# The live numbers of 2026-11-26, in the shape of api/routes/milestones.ts
LIVE = {
    "numPatrons": 4074,
    "numEaAssets": 17,
    "milestones": [
        {"key": "ads", "text": "Ads Removed", "target": 1000, "achieved": "2021-03-01", "link": "x"},
        {"key": "wood", "text": "Wood Vault", "target": 3700, "achieved": "2026-08-11", "link": "x"},
        {"key": "beach", "text": "Beach Vault", "target": 4250, "link": "/vaults/beach"},
        {"key": "photo", "text": "Photogrammetry Course", "target": 4800, "link": "x"},
        {"key": "free", "text": "Free the Add-on", "target": 5000, "link": "x"},
    ],
}


def data(**changes):
    d = copy.deepcopy(LIVE)
    d.update(changes)
    return d


def test_progress():
    m = fixtures.addon_module("utils.milestones")
    s = m.progress(LIVE)
    check(
        s is not None and s["name"] == "Beach Vault" and s["target"] == 4250 and s["count"] == 4074,
        "live data: Beach Vault is next",
        str(s),
    )
    check(
        abs(s["fraction"] - (4074 - 3700) / (4250 - 3700)) < 1e-9,
        "the fraction counts from the last reached goal (0.68)",
        str(s["fraction"]),
    )
    check(not s["reached"], "not reached")
    check(s["link"] == "https://polyhaven.com/vaults/beach", "a path link is completed", str(s["link"]))
    check(m.lines(s) == ("Beach Vault", "176 to go!", "Unlocks at 4,250 patrons"), "the three lines", str(m.lines(s)))

    for name, d in [
        ("no data (the request failed)", None),
        ("not a dict", [1, 2]),
        ("numPatrons missing", {k: v for k, v in LIVE.items() if k != "numPatrons"}),
        ("numPatrons 0 (month boundary)", data(numPatrons=0)),
        ("numPatrons negative", data(numPatrons=-5)),
        ("numPatrons a string", data(numPatrons="4074")),
        ("numPatrons a float", data(numPatrons=4074.5)),
        ("numPatrons a bool", data(numPatrons=True)),
        ("numPatrons None", data(numPatrons=None)),
        ("no milestones key", {"numPatrons": 4074}),
        ("milestones not a list", data(milestones={"a": 1})),
        ("no milestones", data(milestones=[])),
        ("milestones without numeric targets", data(milestones=[{"text": "A"}, {"text": "B", "target": "100"}])),
        (
            "every goal achieved",
            data(milestones=[dict(x, achieved="2026-01-01") for x in LIVE["milestones"]], numPatrons=5100),
        ),
        ("below the highest achieved target", data(numPatrons=3699)),
        ("1 patron", data(numPatrons=1)),
        ("only ??? left", data(milestones=LIVE["milestones"][:2] + [{"key": "t", "text": "???", "target": 4500}])),
        ("a goal without text", data(milestones=LIVE["milestones"][:2] + [{"key": "t", "target": 4500}])),
    ]:
        check(m.progress(d) is None, f"nothing drawn: {name}")

    # ??? is skipped as a goal name: the next named goal, still counted from the last reached one
    soon = [{"key": "t", "text": "??? (soon)", "target": 4000}]
    d = data(milestones=LIVE["milestones"][:2] + soon + LIVE["milestones"][2:])
    s = m.progress(d)
    check(
        s["name"] == "Beach Vault" and abs(s["fraction"] - 374 / 550) < 1e-9,
        "??? skipped: Beach Vault, counted from Wood Vault",
        str(s),
    )

    s = m.progress(data(milestones=list(reversed(LIVE["milestones"]))))
    check(s["name"] == "Beach Vault" and s["target"] == 4250, "milestones in any order are sorted by target")

    # Reached but not marked achieved yet: a full ring, plain wording
    for n in (4250, 4253):
        s = m.progress(data(numPatrons=n))
        check(s["reached"] and s["fraction"] == 1.0, f"{n}: reached, full ring", str(s))
        check(
            m.lines(s) == ("Beach Vault", "Goal reached!", "Unlocks at 4,250 patrons"),
            f"{n}: reached wording",
            str(m.lines(s)),
        )

    # The next goal starting: Beach Vault achieved, a few patrons past it
    beach_done = [dict(x, achieved="2026-12-01") if x["key"] == "beach" else x for x in LIVE["milestones"]]
    s = m.progress(data(numPatrons=4260, milestones=beach_done))
    check(
        s["name"] == "Photogrammetry Course" and abs(s["fraction"] - 10 / 550) < 1e-9,
        "the next goal starts near 0",
        str(s),
    )
    check(
        m.lines(s) == ("Photogrammetry Course", "540 to go!", "Unlocks at 4,800 patrons"), "its lines", str(m.lines(s))
    )
    s = m.progress(data(numPatrons=4250, milestones=beach_done))
    check(s["fraction"] == 0.0 and not s["reached"], "exactly on the last reached goal: an empty ring")

    s = m.progress({"numPatrons": 50, "milestones": [{"key": "a", "text": "First", "target": 200}]})
    check(s["name"] == "First" and abs(s["fraction"] - 0.25) < 1e-9, "no goal reached yet: counted from 0")
    check(m.lines(s) == ("First", "150 to go!", "Unlocks at 200 patrons"), "small numbers")

    # The link: only http(s) addresses and paths on polyhaven.com are opened
    def link(value):
        return m.progress(data(milestones=[dict(LIVE["milestones"][2], link=value)]))["link"]

    for name, value, want in [
        ("https", "https://polyhaven.com/vaults/beach", "https://polyhaven.com/vaults/beach"),
        ("http", "http://example.com/a", "http://example.com/a"),
        ("a path", "/vaults/beach", "https://polyhaven.com/vaults/beach"),
        ("a path with a query", "/a?b=1#c", "https://polyhaven.com/a?b=1#c"),
        ("surrounding whitespace", "  /vaults/beach\n", "https://polyhaven.com/vaults/beach"),
        ("javascript:", "javascript:alert(1)", None),
        ("file:", "file:///c:/x", None),
        ("a bare word", "x", None),
        ("a bare domain", "polyhaven.com/vaults", None),
        ("empty", "", None),
        ("blank", "   ", None),
        ("whitespace inside", "https://a.com/a b", None),
        ("a number", 5, None),
        ("None", None, None),
        ("a list", ["https://a.com"], None),
    ]:
        check(link(value) == want, f"link: {name}", str(link(value)))
    no_link = [{k: v for k, v in LIVE["milestones"][2].items() if k != "link"}]
    check(m.progress(data(milestones=no_link))["link"] is None, "link: missing")

    # numEaAssets: a positive int, not a bool
    for name, value, want in [
        ("17", 17, 17),
        ("1", 1, 1),
        ("a big number", 10**400, 10**400),
        ("0", 0, None),
        ("negative", -3, None),
        ("a float", 17.0, None),
        ("a string", "17", None),
        ("a bool", True, None),
        ("None", None, None),
    ]:
        got = m.ea_assets(data(numEaAssets=value))
        check(got == want, f"numEaAssets: {name}", str(got))
    check(m.ea_assets({k: v for k, v in LIVE.items() if k != "numEaAssets"}) is None, "numEaAssets: missing")
    check(m.ea_assets(None) is None and m.ea_assets([17]) is None, "numEaAssets: no data")


def test_progress_edges():
    m = fixtures.addon_module("utils.milestones")
    first = {"key": "a", "text": "First", "target": 200}

    def goal(text):
        return m.progress({"numPatrons": 50, "milestones": [dict(first, text=text)]})["name"]

    check(m.NAME_MAX == 60, "goal names are cut at 60 characters")
    check(goal("  Wood \n  Vault\t2 ") == "Wood Vault 2", "internal whitespace and newlines collapse to single spaces")
    check(goal("x" * 60) == "x" * 60, "a name of exactly 60 characters is kept")
    cut = goal("word " * 30)
    check(
        len(cut) <= 60 and cut.endswith("\u2026") and "  " not in cut, "a long name is cut, ending in an ellipsis", cut
    )
    cut = goal("y" * 500)
    check(cut == "y" * 59 + "\u2026", "a name with no spaces is cut to 59 characters and the ellipsis", cut)
    check(len(goal("A\n" * 100)) <= 60, "newlines count after they collapse")

    # Absurd numbers give None, never an exception
    for name, d in [
        ("a count of 10**400", data(numPatrons=10**400)),
        ("a target of 10**400", data(milestones=[dict(first, target=10**400)])),
        ("both of 10**400", {"numPatrons": 10**400, "milestones": [dict(first, target=10**400)]}),
        (
            "an achieved target of 10**400",
            data(milestones=[dict(first, achieved="x", target=10**400)] + LIVE["milestones"]),
        ),
    ]:
        try:
            result = m.progress(d)
        except Exception as e:
            result = f"raised {type(e).__name__}"
        check(result is None or isinstance(result, dict), f"{name}: no exception", str(result))
    check(m.progress({"numPatrons": 10**400, "milestones": [first]}) is None, "a count of 10**400: nothing drawn")

    # A target that is not a positive int is not a goal
    only = lambda target: {"numPatrons": 50, "milestones": [dict(first, target=target)]}  # noqa: E731
    for name, target in [
        ("zero", 0), ("negative", -200), ("a float", 200.0), ("a bool", True), ("a string", "200"), ("None", None),
    ]:
        check(m.progress(only(target)) is None, f"a target that is {name}: nothing drawn")
    check(m.progress(only(200)) is not None, "control: the same data with a target of 200 draws")
    s = m.progress(data(milestones=[dict(LIVE["milestones"][2], target=0)] + LIVE["milestones"][:2]
                        + LIVE["milestones"][3:]))
    check(s is not None and s["name"] == "Photogrammetry Course", "a goal with target 0 is skipped, the next one used",
          str(s))


class FakeResponse:
    def __init__(self, status, payload=None, bad_json=False):
        self.status_code, self.payload, self.bad_json = status, payload, bad_json

    def json(self):
        if self.bad_json:
            raise ValueError("not json")
        return self.payload


def test_fetch():
    m = fixtures.addon_module("utils.milestones")
    pool = fixtures.addon_module("utils.http_pool")
    calls = []
    real = pool.get

    def answer(result):
        def get(url, **kwargs):
            calls.append((url, kwargs))
            if isinstance(result, Exception):
                raise result
            return result

        return get

    try:
        pool.get = answer(FakeResponse(200, LIVE))
        check(m.fetch() == LIVE, "fetch: the decoded answer")
        check(
            calls[-1] == ("https://api.polyhaven.com/milestones", {"timeout": 5}),
            "fetch: the endpoint, 5 s timeout",
            str(calls[-1]),
        )
        for name, result in [
            ("timeout", requests.Timeout("slow")),
            ("connection error", requests.ConnectionError("down")),
            ("any exception", RuntimeError("boom")),
            ("404", FakeResponse(404)),
            ("500", FakeResponse(500, LIVE)),
            ("not JSON", FakeResponse(200, bad_json=True)),
        ]:
            pool.get = answer(result)
            check(m.fetch() is None, f"fetch fails quietly: {name}")
            check(m.prepare() == (None, None), f"prepare: nothing to show after {name}")
        pool.get = answer(FakeResponse(200, LIVE))
        ring, ea = m.prepare()
        check(
            ring is not None and ring[0] == ("Beach Vault", "176 to go!", "Unlocks at 4,250 patrons"),
            "prepare: the lines",
            str(ring and ring[0]),
        )
        check(ring[1].shape == (192, 192, 4) and ring[1].dtype == np.float32, "prepare: a 192 px RGBA float buffer")
        check(
            ring[2] == "https://polyhaven.com/vaults/beach" and ea == 17, "prepare: the link and the early access count"
        )
        # No ring to draw (zero patrons) does not lose the early access count
        pool.get = answer(FakeResponse(200, data(numPatrons=0)))
        check(m.prepare() == (None, 17), "prepare: no ring, but the early access count")
    finally:
        pool.get = real


def test_fetch_for_real():
    """Through the add-on's real request path (http_pool) against the local stand-in server: the answer, a 404, and a
    server that does not answer for 20 s, which must cost the 5 s timeout and no more."""
    import bulk_remote

    m = fixtures.addon_module("utils.milestones")
    remote = bulk_remote.Remote(slugs=[])
    real_url = m.URL
    try:
        m.URL = remote.url + "/milestones"
        remote.milestones = LIVE
        check(m.fetch() == LIVE, "real request: the answer")
        remote.milestones = None
        check(m.fetch() is None, "real request: a 404 is no data")
        remote.milestones, remote.milestones_delay = LIVE, 20
        t = time.monotonic()
        result = m.fetch()
        took = time.monotonic() - t
        print(f"MEASURE a server that does not answer: fetch() gave up after {took:.1f} s")
        check(
            result is None and 4.5 < took < 7,
            "a server that does not answer: no data after the 5 s timeout",
            f"{took:.1f} s, {result!r}",
        )
        check(remote.hits.get("/milestones") == 3, "one request each, no retries", str(remote.hits))
    finally:
        m.URL = real_url
        remote.close()


# --- Pixels ----------------------------------------------------------------------------------------------------


def sample(buf, angle_deg, radius):
    """The pixel at an angle (0 = 12 o'clock, clockwise) and radius from the centre; rows are bottom-up."""
    size = buf.shape[0]
    a = math.radians(angle_deg)
    return buf[int(size / 2 + radius * math.cos(a)), int(size / 2 + radius * math.sin(a))]


def is_accent(px, ring):
    return px[3] > 0.99 and np.allclose(px[:3], ring.ACCENT, atol=0.01)


def is_track(px, ring):
    track_colour = np.array(ring.TRACK[:3]) * ring.TRACK[3]
    return abs(px[3] - ring.TRACK[3]) < 0.01 and np.allclose(px[:3], track_colour, atol=0.01)


def test_pixels():
    ring = fixtures.addon_module("utils.milestone_ring")
    size = ring.SIZE
    half = size * ring.THICKNESS / 2
    mid = size / 2 - 1 - half  # the band's centre line
    for f in (0.0, 0.1, 0.25, 0.5, 0.68, 0.9, 1.0):
        buf = ring.ring_pixels(f)
        check(buf.shape == (size, size, 4) and buf.dtype == np.float32, f"{f}: shape and type")
        check(
            np.all(buf[..., :3] <= buf[..., 3:4] + 1e-6) and buf.min() >= 0 and buf.max() <= 1,
            f"{f}: premultiplied, within 0..1",
        )
        corners = [buf[0, 0], buf[0, -1], buf[-1, 0], buf[-1, -1], buf[8, 8], buf[-9, -9]]
        check(all(c[3] == 0 for c in corners), f"{f}: transparent corners")
        check(
            buf[size // 2, size // 2][3] == 0 and all(sample(buf, a, mid * 0.6)[3] == 0 for a in range(0, 360, 15)),
            f"{f}: transparent hole",
        )
        # Accent from 12 o'clock to the end angle and track after it, away from the round ends (half the band each side)
        end = f * 360
        margin = math.degrees(half / mid) + 2
        before = [a for a in range(0, 360, 3) if margin < a < end - margin]
        after = [a for a in range(0, 360, 3) if end + margin < a < 360 - margin]
        check(
            all(is_accent(sample(buf, a, mid), ring) for a in before),
            f"{f}: accent from 12 o'clock clockwise to {end:.0f} deg ({len(before)} samples)",
        )
        check(
            all(is_track(sample(buf, a, mid), ring) for a in after),
            f"{f}: the dim track after {end:.0f} deg ({len(after)} samples)",
        )
        if 0 < f < 1:
            check(
                is_accent(sample(buf, end - 1, mid), ring) or sample(buf, end - 1, mid)[3] > ring.TRACK[3],
                f"{f}: the round end reaches the end angle",
            )
    check(not any(is_accent(px, ring) for px in ring.ring_pixels(0.0).reshape(-1, 4)), "0: not one accent pixel")
    full = ring.ring_pixels(1.0)
    check(all(is_accent(sample(full, a, mid), ring) for a in range(0, 360, 2)), "1: accent all the way round")
    check(
        np.array_equal(ring.ring_pixels(-0.5), ring.ring_pixels(0)) and np.array_equal(ring.ring_pixels(7), full),
        "the fraction is clamped to 0..1",
    )
    edge = [sample(full, a, size / 2 - 1.5)[3] for a in range(0, 360, 7)]
    check(any(0.05 < e < 0.95 for e in edge), "the outer edge is anti-aliased", str(edge[:5]))
    a = full[..., 3:4]
    on_ring = full[..., 3] > 0.01
    straight = full[..., :3][on_ring] / a[on_ring]
    check(
        np.allclose(straight, ring.ACCENT, atol=0.01),
        "no fringe: every partly covered pixel of a full ring is the accent itself",
    )

    icons = fixtures.addon_module("icons")
    icon = icons.icon_pixels("polyhaven")
    check(
        icon is not None and icon.shape == (64, 64, 4),
        "the bundled icon's pixels are readable",
        str(None if icon is None else icon.shape),
    )
    check(
        np.all(icon[..., :3] <= icon[..., 3:4] + 1e-6) and icon[..., 3].max() == 1.0,
        "the icon's pixels come premultiplied",
    )
    buf = ring.ring_pixels(0.68, icon)
    o = (size - 64) // 2
    check(np.allclose(buf[o : o + 64, o : o + 64], icon), "the icon sits in the centre, unchanged")
    check(
        all(buf[size // 2, x][3] == 0 for x in (o - 4, o + 64 + 3)) and sample(buf, 45, mid * 0.8)[3] == 0,
        "transparent between the icon and the ring",
    )
    big = np.ones((size + 2, size + 2, 4), np.float32)
    check(np.array_equal(ring.ring_pixels(0.5, big), ring.ring_pixels(0.5)), "an icon bigger than the ring is left out")

    # The hole is smaller than the image: an icon that fits the image but not the hole is left out too, ring still drawn
    inner = 2 * (mid - half)
    fits = int(inner - ring.ICON_MARGIN)
    messages = []

    class Collect(logging.Handler):
        def emit(self, record):
            messages.append(record.getMessage())

    handler = Collect(logging.WARNING)
    logging.getLogger(ring.__name__).addHandler(handler)
    try:
        for n in (fits + 1, size - 1, size):
            del messages[:]
            out = ring.ring_pixels(0.5, np.ones((n, n, 4), np.float32))
            check(
                np.array_equal(out, ring.ring_pixels(0.5)), f"a {n} px icon, hole {inner:.0f} px: left out, ring drawn"
            )
            check(len(messages) == 1, f"a {n} px icon: one warning", str(messages))
        del messages[:]
        wide = np.ones((20, fits + 1, 4), np.float32)
        check(
            np.array_equal(ring.ring_pixels(0.5, wide), ring.ring_pixels(0.5)) and len(messages) == 1,
            "an icon too wide, though not too tall, is left out with one warning",
            str(messages),
        )
        del messages[:]
        out = ring.ring_pixels(0.5, np.ones((fits, fits, 4), np.float32))
        o = (size - fits) // 2
        check(
            not messages and np.all(out[o : o + fits, o : o + fits] == 1.0),
            f"a {fits} px icon fits: drawn, no warning",
            str(messages),
        )
        out = ring.ring_pixels(0.5, icon)
        c = (size - 64) // 2
        check(
            not messages and np.allclose(out[c : c + 64, c : c + 64], icon),
            "the bundled icon is drawn, no warning",
            str(messages),
        )
    finally:
        logging.getLogger(ring.__name__).removeHandler(handler)

    t = time.perf_counter()
    for _ in range(10):
        ring.ring_pixels(0.68, icon)
    ms = (time.perf_counter() - t) * 100
    print(f"MEASURE ring_pixels(0.68, icon) {ms:.1f} ms")
    check(ms < 100, "drawing the ring's pixels takes under 100 ms", f"{ms:.1f} ms")


# --- Preview and hand-over -------------------------------------------------------------------------------------


def test_preview_and_handover():
    icons = fixtures.addon_module("icons")
    ephemeral = fixtures.addon_module("ephemeral")
    pull = fixtures.addon_module("operators.pull_from_polyhaven")
    ring = fixtures.addon_module("utils.milestone_ring")
    pcoll = icons.preview_collections["ring"]
    check(len(pcoll) == 0 and ephemeral.milestone_ring is None, "before any fetch: no ring preview, nothing to draw")

    buf = ring.ring_pixels(0.3)
    t = time.perf_counter()
    pull.show_milestone_ring((("A", "1 to go!", "Unlocks at 2 patrons"), buf, "https://a.com"), 17)
    print(f"MEASURE show_milestone_ring {(time.perf_counter() - t) * 1000:.2f} ms")
    check(len(pcoll) == 1, "one preview")
    preview = next(iter(pcoll.values()))
    check(tuple(preview.image_size) == (192, 192), "the preview is 192 x 192")
    back = np.empty(192 * 192 * 4, np.float32)
    preview.image_pixels_float.foreach_get(back)
    check(
        np.abs(back.reshape(192, 192, 4) - buf).max() <= 0.5 / 255 + 1e-6,
        "the preview holds the ring's pixels (to 8 bits)",
    )
    check(ephemeral.milestone_ring["lines"] == ("A", "1 to go!", "Unlocks at 2 patrons"), "ephemeral holds the lines")
    check(ephemeral.milestone_ring["link"] == "https://a.com" and ephemeral.ea_assets == 17, "the link and the count")
    first_key = next(iter(pcoll))

    pull.show_milestone_ring((("B", "1 to go!", "Unlocks at 3 patrons"), ring.ring_pixels(0.6), None))
    check(
        len(pcoll) == 1 and first_key not in pcoll,
        "a new ring replaces the old preview: one left, under a new key",
        str(list(pcoll)),
    )
    check(ephemeral.milestone_ring["lines"][0] == "B", "ephemeral holds the new lines")
    check(ephemeral.milestone_ring["link"] is None and ephemeral.ea_assets is None, "a new run replaces link and count")

    pull.show_milestone_ring(None)
    check(
        len(pcoll) == 0 and ephemeral.milestone_ring is None,
        "nothing to show: the preview is freed and nothing is drawn",
    )

    import addon_utils

    pull.show_milestone_ring((("A", "1 to go!", "Unlocks at 2 patrons"), buf, None))
    addon_utils.disable(fixtures.PACKAGE, default_set=True)
    check(not icons.preview_collections, "disable: every preview collection removed, the ring's too")
    addon_utils.enable(fixtures.PACKAGE, default_set=True)
    check(
        len(fixtures.addon_module("icons").preview_collections.get("ring", {"x": 1})) == 0,
        "enable: the ring's collection is back, empty",
    )
    check(fixtures.addon_module("ephemeral").milestone_ring is None, "enable: nothing to draw until the next fetch")
    # Reload Scripts is checked in tests/gui_milestones.py: here the add-on is imported from outside Blender's add-on
    # folders, so Reload Scripts leaves it alone


class ContextProxy:
    """The test session's context, with a window manager that takes any object in modal_handler_add (which wants a real
    operator): execute() can then run on a stand-in for the operator."""

    def __init__(self):
        wm = bpy.context.window_manager

        class WindowManager:
            def __getattr__(self, name):
                return getattr(wm, name)

            def modal_handler_add(self, operator):
                return True

        self.window_manager = WindowManager()

    def __getattr__(self, name):
        return getattr(bpy.context, name)


def new_operator():
    return SimpleNamespace(
        asset_type="all", revalidate=False, prog=0, prog_text=None, num_downloaded=0, recently_downloaded=[],
        th=None, _timer=None, milestone_ring=None, ea_assets=None, reports=[], report=lambda *a: None,
    )


def run_fetch(pull, operator, remote, **patches):
    """execute() on the stand-in operator, then its thread to the end: (seconds execute took, seconds all took)."""
    saved = {name: getattr(pull, name) for name in patches}
    saved_timer = pull.live_jobs.add_timer
    try:
        for name, value in patches.items():
            setattr(pull, name, value)
        pull.live_jobs.add_timer = lambda wm, window, interval=0.1: None
        t = time.monotonic()
        ret = pull.PHA_OT_pull_from_polyhaven.execute(operator, ContextProxy())
        started = time.monotonic() - t
        operator.th.join()
        total = time.monotonic() - t
        check(ret == {"RUNNING_MODAL"}, "execute starts the fetch", str(ret))
        return started, total
    finally:
        for name, value in saved.items():
            setattr(pull, name, value)
        pull.live_jobs.add_timer = saved_timer
        bpy.context.window_manager.pha_props.progress_total = 0


def test_fetch_and_milestones():
    """The milestones request runs beside the fetch and holds it up for MILESTONES_BUDGET at the most, whatever the
    server does; it never fails the fetch; and a run never shows the ring of the one before."""
    import bulk_remote

    pull = fixtures.addon_module("operators.pull_from_polyhaven")
    m = fixtures.addon_module("utils.milestones")
    remote = bulk_remote.Remote(slugs=[])
    budget = pull.MILESTONES_BUDGET
    real_url, real_prepare = m.URL, m.prepare
    no_assets = {"get_asset_list": lambda *a, **k: (None, {})}
    try:
        m.URL = remote.url + "/milestones"
        fixtures.setup_library(fixtures.HDRI)
        check(budget == 5, "the milestones may hold a fetch up for 5 s", str(budget))

        remote.milestones = LIVE
        op = new_operator()
        started, total = run_fetch(pull, op, remote, **no_assets)
        ring = op.milestone_ring
        check(ring is not None and ring[0] == ("Beach Vault", "176 to go!", "Unlocks at 4,250 patrons"),
              "an answer: the ring",
              str(ring and ring[0]))
        check(op.ea_assets == 17, "an answer: the early access count", str(op.ea_assets))
        check(started < 1.5 and total < 3, "an answer: the fetch is not held up", f"{started:.1f} s, {total:.1f} s")

        # The request runs beside the checking: a check that takes 3 s and an answer that takes 3 s end together
        remote.milestones_delay = 3

        def slow_check(*a, **k):
            time.sleep(3)
            return None, True

        slow_assets = {"get_asset_list": lambda *a, **k: (None, {"a_slug": {}}), "update_asset": slow_check}
        op = new_operator()
        started, total = run_fetch(pull, op, remote, **slow_assets)
        print(f"MEASURE a 3 s check and a 3 s answer: the fetch took {total:.1f} s")
        check(op.milestone_ring is not None, "a slow answer inside the bound: the ring")
        check(
            started < 1.5 and 2.8 < total < 4.5,
            "the request runs beside the check, not after it",
            f"{started:.1f}, {total:.1f}",
        )

        # The two bound tests only need the bound honoured, so it is shortened (the 3 s answer above needs the 5 s)
        pull.MILESTONES_BUDGET = budget = 1.0

        # A server trickling one byte every 2 s: every read is quick, the whole takes minutes
        remote.milestones_delay, remote.milestones_trickle = 0, 2
        op = new_operator()
        op.milestone_ring, op.ea_assets = ring, 17  # left over from the run before
        started, total = run_fetch(pull, op, remote, **no_assets)
        print(f"MEASURE a trickling server: the fetch took {total:.1f} s")
        check(started < 1.5, "a trickling server: execute returns at once", f"{started:.1f} s")
        check(budget - 0.3 < total < budget + 1.5, f"a trickling server: the fetch ends at the {budget} s bound",
              f"{total:.1f} s")
        check(op.milestone_ring is None and op.ea_assets is None, "a trickling server: no ring, no count",
              str((op.milestone_ring, op.ea_assets)))
        remote.milestones_trickle = 0

        # A server that does not answer at all
        remote.milestones_delay = 6
        op = new_operator()
        started, total = run_fetch(pull, op, remote, **no_assets)
        check(op.milestone_ring is None and budget - 0.3 < total < budget + 1.5, "no answer: no ring, at the bound",
              f"{total:.1f} s, {op.milestone_ring}")
        remote.milestones_delay = 0

        # An exception in prepare() never reaches the fetch
        def boom(icon=None):
            raise RuntimeError("boom")

        m.prepare = boom
        op = new_operator()
        started, total = run_fetch(pull, op, remote, **no_assets)
        check(op.milestone_ring is None and total < 3, "prepare() raising: the fetch completes, no ring",
              f"{total:.1f} s, {op.milestone_ring}")
        m.prepare = real_prepare

        # The same operator again (Repeat Last): the second run's failure must not leave the first run's ring
        op = new_operator()
        run_fetch(pull, op, remote, **no_assets)
        check(op.milestone_ring is not None, "the first run: a ring")
        remote.milestones = None
        run_fetch(pull, op, remote, **no_assets)
        check(op.milestone_ring is None, "the second run on the same operator, its request failing: no ring",
              str(op.milestone_ring))
        remote.milestones = LIVE
        m.prepare = boom
        run_fetch(pull, op, remote, **no_assets)
        check(op.milestone_ring is None, "the second run, prepare() raising: no ring", str(op.milestone_ring))
    finally:
        pull.MILESTONES_BUDGET = 5
        m.URL, m.prepare = real_url, real_prepare
        remote.close()


# --- Sidebar ---------------------------------------------------------------------------------------------------


def draw_sidebar(width=300):
    cls = bpy.types.PHA_PT_sidebar
    context = SimpleNamespace(
        area=SimpleNamespace(regions=[SimpleNamespace(type="TOOLS", width=width)]),
        space_data=SimpleNamespace(params=SimpleNamespace(filter_search="")),
        window_manager=bpy.context.window_manager,
        region=SimpleNamespace(width=width),
    )
    layout = Rec()
    cls.draw(PanelProxy(cls, layout), context)
    return layout


def labels_of(log):
    return [k.get("text") for name, a, k in log if name == "label"]


ROADMAP = "Poly Haven Roadmap"


def has_func(**available):
    """A stand-in for sidebar._layout_has: which UILayout methods this pretend Blender has."""
    return lambda name: available.get(name, False)


def test_sidebar():
    fixtures.load_addon()
    sidebar = fixtures.addon_module("ui.PT_sidebar")
    ephemeral = fixtures.addon_module("ephemeral")
    support_box = fixtures.addon_module("utils.support_box")
    saved = (sidebar.early_access, support_box._hidden, ephemeral.milestone_ring, sidebar._layout_has)
    lines = ("Beach Vault", "176 to go!", "Unlocks at 4,250 patrons")
    ring = {"icon_id": 1234, "lines": lines, "link": None}
    try:
        sidebar._layout_has = has_func()  # plain labels, whatever this Blender has; the other paths are below
        for hidden in (False, True):
            support_box._hidden = hidden
            for ea in (True, False):
                where = f"early access {ea}, support box hidden {hidden}"
                sidebar.early_access = ea
                ephemeral.milestone_ring = None
                plain = draw_sidebar().log
                check(
                    not any(name in ("template_icon", "split") for name, _, _ in plain),
                    f"{where}, no ring data: no ring",
                )
                ephemeral.milestone_ring = ring
                log = draw_sidebar().log
                icon = [(a, k) for name, a, k in log if name == "template_icon"]
                check(
                    icon == [((), {"icon_value": 1234, "scale": sidebar.RING_SCALE})],
                    f"{where}: the ring from the cached icon id",
                    str(icon),
                )
                check(log[: len(plain)] == plain, f"{where}: the ring comes last, everything above it is as without it")
                check(
                    log[len(plain)] == ("separator", (), {"type": "LINE"}),
                    f"{where}: a line separates the ring from what is above it",
                    str(log[len(plain)]),
                )
                check(
                    labels_of(log[len(plain) :]) == [ROADMAP, f"Next: {lines[0]}", lines[1], lines[2]],
                    f"{where}: the four lines",
                    str(labels_of(log[len(plain) :])),
                )
        sidebar.early_access = True
        support_box._hidden = False
        ephemeral.milestone_ring = None
        check(draw_sidebar().log == [], "early access, no ring data: the sidebar draws nothing, as before")

        # The dimmed last line, below the headline: the dimmed row is made after the headline is drawn
        ephemeral.milestone_ring = ring
        layout = draw_sidebar()
        names = [n for n, a, k in layout.log]
        head = layout.log.index(("label", (), {"text": lines[1]}))
        check(head < names.index("row", names.index("split")), "the headline is drawn before the dimmed unlock row")
        check(layout.log[-1] == ("label", (), {"text": lines[2]}), "the unlock line is the last thing drawn")

        # label_markdown (some 5.3 builds): a heading, the goal and a link in the dimmed unlock line
        sidebar._layout_has = has_func(label_markdown=True)
        ephemeral.milestone_ring = ring
        log = draw_sidebar().log
        md = [k["text"] for n, a, k in log if n == "label_markdown"]
        check(
            md == ["### **176 to go!**", "Unlocks at 4,250 [patrons](https://polyhaven.com/vaults)"],
            "label_markdown: heading with a bold headline, linked word",
            str(md),
        )
        check(
            labels_of(log) == [ROADMAP, "Next: Beach Vault"],
            "label_markdown, no link: the title and the goal are plain labels",
            str(labels_of(log)),
        )
        check(("set_active", (False,), {}) in log, "label_markdown: the unlock line is in a dimmed row")
        names = [n for n, a, k in log]
        check(
            names.index("label_markdown") < names.index("row", names.index("split")),
            "label_markdown: the headline is drawn before the dimmed row",
        )
        url = "https://polyhaven.com/vaults/beach"
        ephemeral.milestone_ring = dict(ring, link=url)
        layout = draw_sidebar()
        md = [k["text"] for n, a, k in layout.log if n == "label_markdown"]
        check(
            md[0] == f"Next: [Beach Vault]({url})" and not layout.ops and "Beach Vault" not in labels_of(layout.log),
            "label_markdown, with a link: the goal is a markdown link after Next:",
            str(md),
        )
        ephemeral.milestone_ring = dict(ring, lines=("Beach Vault", "Goal reached!", "Unlocks at 4,250 patrons"))
        md = [k["text"] for n, a, k in draw_sidebar().log if n == "label_markdown"]
        check(md[0] == "### **Goal reached!**", "label_markdown: the reached headline is a bold heading", str(md))
        sidebar._layout_has = has_func()
        ephemeral.milestone_ring = ring
        log = draw_sidebar().log
        check(
            not any(n == "label_markdown" for n, a, k in log) and "176 to go!" in labels_of(log),
            "without label_markdown: plain labels",
        )

        # The goal: "Next: " plus plain text, or a markdown link, else a url_open button labelled Next: and the name (layout.link
        # is not used, whatever this Blender has)
        url = "https://polyhaven.com/vaults/beach"
        for name, available in [("link method", has_func(link=True)), ("no link method", has_func())]:
            sidebar._layout_has = available
            ephemeral.milestone_ring = dict(ring, link=url)
            layout = draw_sidebar()
            found = [(idname, child) for idname, kw, child in layout.ops if kw.get("text") == "Next: Beach Vault"]
            check(
                len(found) == 1 and found[0][0] == "wm.url_open" and found[0][1].url == url,
                f"{name}: a wm.url_open button labelled Next: and the goal name, with the url",
                str(layout.summary()),
            )
            check(
                not any(n == "link" for n, a, k in layout.log) and "Next: Beach Vault" not in labels_of(layout.log),
                f"{name}: no layout.link, no plain Next: label",
            )
            ephemeral.milestone_ring = ring  # no usable link
            layout = draw_sidebar()
            check(
                labels_of(layout.log)[:2] == [ROADMAP, "Next: Beach Vault"] and not layout.ops,
                f"no usable link, {name}: Next: and the name as a plain label",
                str(layout.summary()),
            )
        sidebar._layout_has = saved[3]
        rna = bpy.types.UILayout.bl_rna.functions
        print(f"MEASURE blender {bpy.app.version_string}: link {sidebar._layout_has('link')}, "
              f"label_multiline {sidebar._layout_has('label_multiline')}, "
              f"label_markdown {sidebar._layout_has('label_markdown')}")
        check(
            all(sidebar._layout_has(n) == (n in rna) for n in ("link", "label_multiline", "label_markdown")),
            "the real detection reads UILayout's RNA",
        )
        check(
            sidebar._layout_has("link") == (bpy.app.version >= (5, 2, 0))
            and sidebar._layout_has("label_multiline") == (bpy.app.version >= (5, 3, 0)),
            "link is there from 5.2, label_multiline from 5.3",
        )

        # A long name stays on one line, at any width
        sidebar._layout_has = has_func()
        long = dict(ring, lines=("Photogrammetry Course", "540 to go!", "Unlocks at 4,800 patrons"))
        for width in (220, 240, 320):
            ephemeral.milestone_ring = long
            log = draw_sidebar(width).log
            split = [k for name, a, k in log if name == "split"]
            check(
                split and split[0].get("align") is True and 0 < split[0]["factor"] <= 0.5,
                f"{width} px: an aligned split, factor {split and round(split[0]['factor'], 3)}",
            )
            check(
                labels_of(log) == [ROADMAP, f"Next: {long['lines'][0]}", *long["lines"][1:]],
                f"{width} px: a long goal name stays on one line",
                str(labels_of(log)),
            )
    finally:
        sidebar.early_access, support_box._hidden, ephemeral.milestone_ring, sidebar._layout_has = saved


def test_draw_cost():
    """draw() reads the cached icon id and strings: no pixel work, file access or request."""
    ephemeral = fixtures.addon_module("ephemeral")
    ring = fixtures.addon_module("utils.milestone_ring")
    milestones = fixtures.addon_module("utils.milestones")
    icons = fixtures.addon_module("icons")
    saved = (ephemeral.milestone_ring, ring.ring_pixels, milestones.fetch, icons.set_ring)
    called = []
    try:
        ring.ring_pixels = milestones.fetch = icons.set_ring = lambda *a, **k: called.append(1)
        ephemeral.milestone_ring = {"icon_id": 1, "lines": ("a", "b", "c")}
        t = time.perf_counter()
        for _ in range(200):
            draw_sidebar()
        print(f"MEASURE sidebar draw with the ring, fake layout: {(time.perf_counter() - t) / 200 * 1000:.3f} ms")
        check(not called, "drawing never makes pixels, previews or requests")
    finally:
        ephemeral.milestone_ring, ring.ring_pixels, milestones.fetch, icons.set_ring = saved


if __name__ == "__main__":
    fixtures.setup_library(fixtures.HDRI)
    fixtures.load_addon()
    fixtures.run(
        test_progress,
        test_progress_edges,
        test_fetch,
        test_fetch_for_real,
        test_pixels,
        test_preview_and_handover,
        test_fetch_and_milestones,
        test_sidebar,
        test_draw_cost,
    )
