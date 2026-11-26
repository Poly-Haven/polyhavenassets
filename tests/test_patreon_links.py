"""The four Patreon buttons open the same page, each tagged with where the click came from (constants.patreon_url)."""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
from fixtures import check  # noqa: E402
from test_support_box import Rec, draw_sidebar  # noqa: E402

BASE = "https://www.patreon.com/polyhaven/overview"


def tag(surface):
    return f"{BASE}?utm_source=blender-addon&utm_content={surface}"


def urls(layout):
    return [child.url for idname, kw, child in layout.ops if idname == "wm.url_open" and hasattr(child, "url")]


def test_links():
    fixtures.load_addon()
    constants = fixtures.addon_module("constants")
    sidebar = fixtures.addon_module("ui.PT_sidebar")
    info_box = fixtures.addon_module("ui.asset_info_box")
    lib_support = fixtures.addon_module("ui.asset_lib_support")

    check(constants.patreon_url("x") == tag("x"), "patreon_url builds the tagged page", constants.patreon_url("x"))

    saved = sidebar.early_access
    try:
        sidebar.early_access = False
        found = urls(draw_sidebar())
    finally:
        sidebar.early_access = saved
    check(found == [tag("sidebar")], "sidebar: the Patreon button", str(found))

    slug = "tmp_patreon_links"
    info_box.ASSET_INFO[slug] = {"authors": ["A"], "date_published": 0, "sponsors": []}
    try:
        layout = Rec()
        info_box.draw(None, SimpleNamespace(), layout, slug)
    finally:
        del info_box.ASSET_INFO[slug]
    found = [u for u in urls(layout) if u.startswith(BASE)]
    check(found == [tag("sponsor-help"), tag("asset-info")], "asset info: the sponsors help icon and the Support us! button", str(found))

    layout = Rec()
    context = SimpleNamespace(space_data=SimpleNamespace(params=SimpleNamespace(asset_library_reference="Poly Haven")))
    lib_support.ui(SimpleNamespace(layout=layout), context)
    found = urls(layout)
    check(found == [tag("asset-metadata")], "asset metadata panel: the Support us! button", str(found))


if __name__ == "__main__":
    fixtures.setup_library()
    fixtures.run(test_links)
