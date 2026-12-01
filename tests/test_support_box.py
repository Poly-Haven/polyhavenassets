"""The support box in the asset browser sidebar (ui/PT_sidebar.py): shown without early access, gone with it, and gone for
good after "Already a patron? Hide this", which persists in a marker file (utils/support_box.py).

The marker file lives in the real data folder, so these tests point it at the work folder and put it back afterwards.
"""

import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
from fixtures import FakeLayout, PanelProxy, check  # noqa: E402

TMP = fixtures.WORK / "support_box"


class Rec(FakeLayout):
    """A FakeLayout that also keeps every operator button it drew, with the sub-layout that took its properties."""

    def __init__(self, *args, ops=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.ops = [] if ops is None else ops

    def _child(self):
        return Rec(self.log, self.headers, self.pointers, self.uses, ops=self.ops)

    def __setattr__(self, name, value):
        if name == "active":  # a dimmed row, recorded where it was set
            self.log.append(("set_active", (value,), {}))
        super().__setattr__(name, value)

    def operator(self, idname, **kwargs):
        child = super().__getattr__("operator")(idname, **kwargs)
        self.ops.append((idname, kwargs, child))
        return child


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


def texts(layout):
    return [kw.get("text") for name, args, kw in layout.log if name in ("label", "label_multiline")]


def buttons(layout):
    return {kw.get("text"): (idname, child) for idname, kw, child in layout.ops}


def test_box():
    fixtures.load_addon()
    sidebar = fixtures.addon_module("ui.PT_sidebar")
    support_box = fixtures.addon_module("utils.support_box")
    TMP.mkdir(parents=True, exist_ok=True)
    ephemeral = fixtures.addon_module("ephemeral")
    saved = (
        sidebar.early_access, support_box.HIDDEN_FILE, support_box._hidden, ephemeral.ea_assets, sidebar._layout_has
    )
    try:
        support_box.HIDDEN_FILE = str(TMP / "data" / "support_box_hidden")
        shutil.rmtree(TMP / "data", ignore_errors=True)
        support_box._hidden = None

        sidebar.early_access = False
        ephemeral.ea_assets = None
        layout = draw_sidebar()
        shown = " ".join(texts(layout))
        first = "Everything in this library is free and CC0, funded by people like you on Patreon."
        check(first in shown, "no early access: the first paragraph is drawn", shown)
        more = "Donate $3 to get early access to more assets before anyone else."
        check(more in shown, "no count yet: the sentence says more", shown)
        check(
            "we'll stop selling this add-on" not in shown and "funded mostly by our patrons" not in shown,
            "the old text is gone",
        )
        found = buttons(layout)
        check(set(found) == {"Support us on Patreon", "Already a patron? Hide this"}, "no early access: the two buttons", str(list(found)))
        check(found["Support us on Patreon"][0] == "wm.url_open" and found["Support us on Patreon"][1].url.startswith("https://www.patreon.com/polyhaven/overview"), "the Patreon button opens the Patreon page")
        check(found["Already a patron? Hide this"][0] == "pha.hide_support_box", "the hide button runs pha.hide_support_box")
        kwargs = {kw.get("text"): kw for idname, kw, child in layout.ops}
        check(kwargs["Already a patron? Hide this"].get("emboss") is False, "the hide button is flat")
        check("emboss" not in kwargs["Support us on Patreon"], "the Patreon button keeps its look")

        sidebar.early_access = True
        layout = draw_sidebar()
        check(not buttons(layout) and not texts(layout), "early access: nothing is drawn", str(layout.summary()))

        # The second paragraph's count comes from the /milestones response; both ways of drawing the paragraphs
        sidebar.early_access = False
        first = "Everything in this library is free and CC0, funded by people like you on Patreon."
        for count, second in [
            (17, "Donate $3 to get early access to 17 more assets before anyone else."),
            (1234, "Donate $3 to get early access to 1,234 more assets before anyone else."),
            (None, "Donate $3 to get early access to more assets before anyone else."),
        ]:
            ephemeral.ea_assets = count
            sidebar._layout_has = lambda name: name == "label_multiline"
            layout = draw_sidebar()
            multi = [k for name, a, k in layout.log if name == "label_multiline"]
            check(
                multi == [{"text": first, "alignment": "CENTER"}, {"text": second, "alignment": "CENTER"}],
                f"count {count}, label_multiline: the two paragraphs, centred",
                str(multi),
            )
            check(
                not [1 for name, a, k in layout.log if name == "label"],
                f"count {count}, label_multiline: paragraph() is not used",
            )
            sidebar._layout_has = lambda name: False
            layout = draw_sidebar()
            want = Rec()
            col = want.column()
            width = 300 / sidebar.dpi_factor()
            sidebar.paragraph(first, width, col)
            sidebar.paragraph(second, width, col)
            check(
                texts(layout) == texts(want) and texts(want),
                f"count {count}, no label_multiline: the paragraph() lines",
                str(texts(layout)),
            )
            check(
                not [1 for name, a, k in layout.log if name == "label_multiline"], f"count {count}: no label_multiline"
            )
        sidebar._layout_has = saved[4]

        # The hide operator
        op = bpy.types.PHA_OT_hide_support_box
        check(op.bl_description == "Don't show this message again", "the operator's tooltip")
        check("UNDO" not in op.bl_options, "the operator makes no undo entry")
        sidebar.early_access = False
        check(not support_box.is_hidden() and buttons(draw_sidebar()), "before hiding: shown")
        check(bpy.ops.pha.hide_support_box() == {"FINISHED"}, "the operator finishes")
        check(support_box.is_hidden() and not buttons(draw_sidebar()) and not texts(draw_sidebar()), "after hiding: the box is gone")
        check(Path(support_box.HIDDEN_FILE).is_file(), "the choice is in the marker file")

        # A new session (nothing cached) reads the file; without the file the box is back
        support_box._hidden = None
        check(support_box.is_hidden() and not buttons(draw_sidebar()), "persists: a new session still hides it")
        Path(support_box.HIDDEN_FILE).unlink()
        support_box._hidden = None
        check(not support_box.is_hidden() and buttons(draw_sidebar()), "deleting the marker file brings the box back")

    finally:
        sidebar.early_access, support_box.HIDDEN_FILE, support_box._hidden = saved[:3]
        ephemeral.ea_assets, sidebar._layout_has = saved[3:]
        shutil.rmtree(TMP / "data", ignore_errors=True)


if __name__ == "__main__":
    fixtures.setup_library()
    fixtures.run(test_box)
