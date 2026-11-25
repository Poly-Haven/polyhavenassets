import bpy

from ..utils import bulk_state
from . import bulk_common


class PHA_UL_bulk_assets(bpy.types.UIList):
    """One row per asset: select checkbox, name, type, max resolution, what is on disk, publish date, size to fetch.
    Rows are drawn from the precomputed lists of utils/bulk_state.BulkData, looked up by the item's index."""

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index, flt_flag):
        d = bulk_state.get_data(data)
        delete = data.mode == "DELETE"
        cells = bulk_common.columns(layout, mode=data.mode)
        cells[0].prop(item, "selected", text="")
        cells[1].label(text=item.name)
        if d is None:
            return
        if delete:  # Name, Type, On disk, Frees
            cells[2].label(text=d.type_label[index])
            cells[3].label(text=d.on_disk_label[index])
            right = cells[4].row()
            right.alignment = "RIGHT"
            if d.bytes[index] < 0:
                right.label(text="?")
            elif d.bytes[index] == 0:
                right.label(text="", icon="CHECKMARK")
            else:
                right.label(text=d.bytes_label[index])
            return
        cells[2].label(text=d.type_label[index])
        cells[3].label(text=d.max_label[index])
        cells[4].label(text=d.on_disk_label[index])
        cells[5].label(text=d.date_label[index])
        right = cells[6].row()
        right.alignment = "RIGHT"
        if d.bytes[index] == 0:
            right.label(text="", icon="CHECKMARK")
        else:
            right.label(text=d.bytes_label[index])

    def draw_filter(self, context, layout):
        pass  # The dialog has its own filters; Blender's built-in filter row stays hidden

    def filter_items(self, context, data, propname):
        d = bulk_state.get_data(data)
        n = len(getattr(data, propname))
        if d is None:
            return [0] * n, []
        flags = d.filter_result(data)[0]
        return flags, d.order(data.sort_by, data.sort_reverse)


classes = (PHA_UL_bulk_assets,)
_attached = []


def _owner():
    """The add-on's PHAProperties class (the one behind wm.pha_props), which has to be registered already."""
    from .. import PHAProperties

    return PHAProperties


def _attach(name):
    owner = _owner()
    if name not in owner.bl_rna.properties:
        setattr(owner, name, bpy.props.PointerProperty(type=bulk_state.PHABulkState))
        _attached.append(name)


def register():
    """Registers the property groups, the list, and bulk_download / bulk_delete on wm.pha_props (PHAProperties has to be
    registered already). Safe to call twice."""
    for cls in bulk_state.classes + classes:
        try:
            bpy.utils.register_class(cls)
        except ValueError as e:
            if "already registered" not in str(e):
                raise
    _attach("bulk_download")
    _attach("bulk_delete")


def unregister():
    owner = _owner()
    for name in _attached:
        if name in owner.bl_rna.properties:
            delattr(owner, name)
    _attached.clear()
    bulk_state._data.clear()
    for cls in reversed(bulk_state.classes + classes):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:  # not registered
            pass
