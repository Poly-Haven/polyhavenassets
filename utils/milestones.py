"""Progress toward the next funding milestone, for the ring in the asset browser sidebar (ui/PT_sidebar.py).

The fetch operator starts prepare() on a thread of its own, which asks the API once and returns the ring's three lines
of text and its pixels; the operator puts them on screen on the main thread. Everything here except fetch() is plain
Python on plain data, with no bpy calls, so it can run in that thread and be tested without a window.
"""

import logging

from ..constants import API_URL
from . import milestone_ring

log = logging.getLogger(__name__)

URL = f"{API_URL}/milestones"
TIMEOUT = 5  # seconds per connect and per read of the request; the fetch's own total bound is in the operator
NAME_MAX = 60  # characters of a goal name shown


def fetch():
    """The decoded /milestones response, or None on any failure. Never raises. Worker thread: no bpy."""
    from . import http_pool

    try:
        res = http_pool.get(URL, timeout=TIMEOUT)
        if res.status_code != 200:
            log.warning(f"Milestones request returned {res.status_code}")
            return None
        return res.json()
    except Exception as e:
        log.warning(f"[{type(e).__name__}] Could not fetch milestones from {URL}")
        return None


def _is_count(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _display_name(text):
    """A goal's name on one line, cut to NAME_MAX characters with an ellipsis."""
    name = " ".join(text.split())
    return name if len(name) <= NAME_MAX else name[: NAME_MAX - 1].rstrip() + "\u2026"


def _link(value):
    """A goal's link as an address to open: http(s) as it is, a path on polyhaven.com completed, anything else None."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or any(c.isspace() for c in value):
        return None
    if value.startswith("/"):
        return "https://polyhaven.com" + value
    return value if value.startswith(("http://", "https://")) else None


def ea_assets(data):
    """How many assets are in early access (numEaAssets), or None when the response has no usable number."""
    count = data.get("numEaAssets") if isinstance(data, dict) else None
    return count if _is_count(count) and count > 0 else None


def progress(data):
    """Where we are between the last reached goal and the next one, as a dict (name, link, count, target, fraction,
    reached), or None when nothing should be drawn: no data, no positive patron count, no milestones, no goal left, a
    count below a goal already reached (the API can return 0 patrons at a month boundary) or a number too big to work
    with. Goals whose target is not a positive int are ignored."""
    if not isinstance(data, dict):
        return None
    count = data.get("numPatrons")
    if not _is_count(count) or count <= 0:
        return None
    milestones = data.get("milestones")
    if not isinstance(milestones, list):
        return None
    milestones = sorted(
        (m for m in milestones if isinstance(m, dict) and _is_count(m.get("target")) and m["target"] > 0),
        key=lambda m: m["target"],
    )
    reached = [m["target"] for m in milestones if m.get("achieved")]
    if reached and count < max(reached):
        return None
    # "???" stands for a goal that is not announced yet: no name to show, so aim for the next one with a name
    upcoming = [
        m
        for m in milestones
        if not m.get("achieved") and isinstance(m.get("text"), str) and m["text"].strip() and "???" not in m["text"]
    ]
    if not upcoming:
        return None
    goal = upcoming[0]
    target = goal["target"]
    previous = max([t for t in reached if t < target], default=0)
    # Progress since the last reached goal, not along the whole roadmap: that would read as nearly there while
    # hundreds of patrons are still needed
    span = target - previous
    try:
        fraction = (count - previous) / span if span > 0 else float(count >= target)
    except OverflowError:  # a count too big for a float
        return None
    return {
        "name": _display_name(goal["text"]),
        "link": _link(goal.get("link")),
        "count": count,
        "target": target,
        "fraction": min(1.0, max(0.0, fraction)),
        "reached": count >= target,  # the API has not marked it achieved yet
    }


def lines(state):
    """The three labels beside the ring: the goal, what is left, and what reaching it unlocks."""
    left = "Goal reached!" if state["reached"] else f"{state['target'] - state['count']:,} to go!"
    return (state["name"], left, f"Unlocks at {state['target']:,} patrons")


def prepare(icon=None):
    """Worker thread: (ring, ea_assets). ring is (lines, pixels, link), or None when there is nothing to show; ea_assets
    comes from the same response whether or not there is a ring. icon: the pixels to put in the middle (see
    icons.icon_pixels), read on the main thread beforehand."""
    data = fetch()
    state = progress(data)
    if state is None:
        return None, ea_assets(data)
    return (lines(state), milestone_ring.ring_pixels(state["fraction"], icon), state["link"]), ea_assets(data)
