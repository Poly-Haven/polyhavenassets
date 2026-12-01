"""HDRI controls: Gamma, Saturation and Mirror on the per-asset HDRI node group, plus read/write/reset of all seven.

Pure functions on Blender data: no imports from the add-on package, so make_blend.py can load this file by path
and a property getter/setter can call it with just a World. The node tree is the only state (nothing is stored on
the World); the only extra data is `ph_hdri_version` on the group and `ph_ctrl`/`ph_ver` tags on injected nodes.

Old worlds are upgraded lazily: getters never write, and set_value() upgrades the world's group the first time one
of the new controls (Gamma, Saturation, Mirror) is changed. See upgrade_group().
"""

import bpy

VERSION = 2  # Value of group["ph_hdri_version"] once the new inputs exist (a group without it is version 1)

ROTATION = "Rotation"
STRENGTH = "Strength (EVs)"
WARMTH = "Warmth"
TINT = "Tint"
GAMMA = "Gamma"
SATURATION = "Saturation"
MIRROR = "Mirror"

OLD_CONTROLS = (ROTATION, STRENGTH, WARMTH, TINT)
NEW_CONTROLS = (GAMMA, SATURATION, MIRROR)
CONTROLS = OLD_CONTROLS + NEW_CONTROLS

DEFAULTS = {ROTATION: 0.0, STRENGTH: 0.0, WARMTH: 0.0, TINT: 0.0, GAMMA: 1.0, SATURATION: 1.0, MIRROR: False}
# Hard limits (name: (min, max)), the same as the group interface sockets
RANGES = {
    ROTATION: (-10000.0, 10000.0),
    STRENGTH: (-10.0, 10.0),
    WARMTH: (-100.0, 100.0),
    TINT: (-100.0, 100.0),
    GAMMA: (0.01, 10.0),
    SATURATION: (0.0, 10.0),
}
SOFT_RANGES = {GAMMA: (0.2, 3.0), SATURATION: (0.0, 2.0)}
DESCRIPTIONS = {
    GAMMA: "Adjusts contrast. Values above 1 also brighten the sun strongly",
    SATURATION: "Colour saturation of the HDRI",
    MIRROR: "Flips the HDRI left to right. The centre of the image stays in place and Rotation turns the same way. "
    "Lights aligned to the HDRI by hand, or by the Sun Position add-on, end up mirrored too",
}

LINKED_REASON = "Linked: use Append to adjust"


# --- Finding things ------------------------------------------------------------------------------------------


def is_hdri_group(tree):
    """Our HDRI group: contains an Environment Texture and has the Rotation and Strength (EVs) inputs."""
    if tree is None or getattr(tree, "bl_idname", "") != "ShaderNodeTree":
        return False
    names = {item.name for item in tree.interface.items_tree if item.item_type == "SOCKET" and item.in_out == "INPUT"}
    if ROTATION not in names or STRENGTH not in names:
        return False
    return any(n.type == "TEX_ENVIRONMENT" for n in tree.nodes)


def find_group_node(world):
    """The group node of the world's node tree that instances our HDRI group, or None."""
    if world is None or not world.use_nodes or world.node_tree is None:
        return None
    for node in world.node_tree.nodes:
        if node.type == "GROUP" and is_hdri_group(node.node_tree):
            return node
    return None


def has_legacy_group(world):
    """True for a world made by an add-on version from before Feb 2023: its group has a Rotation and a plain "Strength" input
    (a multiplier; "Strength (EVs)" came with Warmth and Tint) and an Environment Texture. It has nothing to adjust here, and
    it is as it was meant to be, so panels draw it as they always did: the header and the info, without controls."""
    if world is None or not world.use_nodes or world.node_tree is None:
        return False
    for node in world.node_tree.nodes:
        tree = node.node_tree if node.type == "GROUP" else None
        if tree is None or getattr(tree, "bl_idname", "") != "ShaderNodeTree":
            continue
        names = {item.name for item in tree.interface.items_tree if item.item_type == "SOCKET" and item.in_out == "INPUT"}
        if {ROTATION, "Strength"} <= names and STRENGTH not in names and any(n.type == "TEX_ENVIRONMENT" for n in tree.nodes):
            return True
    return False


def find_group(world):
    """The HDRI node group of a world, or None if the world has none we recognise."""
    node = find_group_node(world)
    return node.node_tree if node else None


def group_version(group):
    return int(group.get("ph_hdri_version", 1))


def has_new_inputs(group):
    names = {item.name for item in group.interface.items_tree if item.item_type == "SOCKET" and item.in_out == "INPUT"}
    return all(name in names for name in NEW_CONTROLS)


def is_upgraded(world):
    """True if the world's group already has the Gamma, Saturation and Mirror inputs."""
    group = find_group(world)
    return group is not None and group_version(group) >= VERSION and has_new_inputs(group)


def _is_linked(id_block):
    return id_block is None or id_block.library is not None or id_block.override_library is not None


def check_editable(world):
    """(ok, reason). Not editable when there is no HDRI group or the world or its group is linked data."""
    node = find_group_node(world)
    if node is None:
        return False, "This world's Poly Haven node group was removed or changed."
    if _is_linked(world) or _is_linked(node.node_tree):
        return False, LINKED_REASON
    return True, ""


# --- Upgrading -----------------------------------------------------------------------------------------------


def _tagged(group, role):
    for node in group.nodes:
        if node.get("ph_ctrl") == role:
            return node
    return None


def _new_node(group, idname, role, label, location):
    node = group.nodes.new(idname)
    node.name = f"PH {label}"
    node.label = f"{label} (Poly Haven)"
    node.location = location
    node["ph_ctrl"] = role
    node["ph_ver"] = 1
    return node


def _input_link(group, node, socket_name):
    for link in group.links:
        if link.to_node == node and link.to_socket.name == socket_name:
            return link
    return None


def _anchors(group):
    """The nodes the new ones are wired between, or None if the group is not shaped like ours.
    Returns (group input, background, mapping-side link into the environment texture, link into Background Color)."""
    group_input = next((n for n in group.nodes if n.type == "GROUP_INPUT"), None)
    background = next((n for n in group.nodes if n.type == "BACKGROUND"), None)
    env = next((n for n in group.nodes if n.type == "TEX_ENVIRONMENT"), None)
    if not (group_input and background and env):
        return None
    vec_link = _input_link(group, env, "Vector")
    color_link = _input_link(group, background, "Color")
    if vec_link is None or color_link is None:
        return None
    return group_input, background, vec_link, color_link


def _add_socket(group, name, socket_type, default):
    socket = group.interface.new_socket(name, in_out="INPUT", socket_type=socket_type)
    socket.default_value = default
    socket.description = DESCRIPTIONS.get(name, "")
    if name in RANGES:
        socket.min_value, socket.max_value = RANGES[name]
    return socket


def _group_instances(group):
    """Every group node, in any node tree of this file, that instances `group`."""
    trees = [d.node_tree for coll in (bpy.data.worlds, bpy.data.materials, bpy.data.lights) for d in coll]
    trees += list(bpy.data.node_groups)
    return [n for t in trees if t is not None for n in t.nodes if n.type == "GROUP" and n.node_tree == group]


def upgrade_group(group):
    """Add the Gamma, Saturation and Mirror inputs and nodes to an HDRI group, in place. Idempotent.

    Colour order becomes Environment, Warmth, Gamma, Saturation, Background; Mirror multiplies the vector between
    the Mapping node and the Environment texture by (1, -1, 1). Existing input values are kept. The new inputs of
    every node instance of the group (any world, any file datablock) are set to their defaults, because Blender
    gives new inputs of existing instances the value 0, not the interface default. Instances are only touched when
    this call adds the socket, so running it again never overwrites a user's values.

    Returns True when the group is upgraded (now or before). Returns False, changing nothing, if the group is
    linked data or is not shaped like our HDRI group.
    """
    if not is_hdri_group(group) or _is_linked(group):
        return False
    anchors = _anchors(group)
    if anchors is None and not (has_new_inputs(group) and group_version(group) >= VERSION):
        return False

    existing = {i.name for i in group.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "INPUT"}
    added = []
    if GAMMA not in existing:
        _add_socket(group, GAMMA, "NodeSocketFloat", DEFAULTS[GAMMA])
        added.append(GAMMA)
    if SATURATION not in existing:
        _add_socket(group, SATURATION, "NodeSocketFloat", DEFAULTS[SATURATION])
        added.append(SATURATION)
    if MIRROR not in existing:
        _add_socket(group, MIRROR, "NodeSocketBool", DEFAULTS[MIRROR])
        added.append(MIRROR)

    if anchors is not None:
        group_input, background, vec_link, color_link = anchors
        nodes, links = group.nodes, group.links
        bx, by = background.location

        if _tagged(group, "gamma") is None:
            src = color_link.from_socket
            gamma = _new_node(group, "ShaderNodeGamma", "gamma", "Gamma", (bx - 200, by - 420))
            links.new(src, gamma.inputs["Color"])
            links.new(group_input.outputs[GAMMA], gamma.inputs["Gamma"])
            hsv = _tagged(group, "saturation")
            if hsv is None:
                hsv = _new_node(group, "ShaderNodeHueSaturation", "saturation", "Saturation", (bx - 200, by - 620))
                hsv.inputs["Hue"].default_value = 0.5
                hsv.inputs["Value"].default_value = 1.0
                hsv.inputs["Fac"].default_value = 1.0
                links.new(group_input.outputs[SATURATION], hsv.inputs["Saturation"])
            links.new(gamma.outputs["Color"], hsv.inputs["Color"])
            links.new(hsv.outputs["Color"], background.inputs["Color"])

        if _tagged(group, "mirror_flip") is None:
            src = vec_link.from_socket
            mx, my = vec_link.from_node.location
            m_math = _new_node(group, "ShaderNodeMath", "mirror_math", "Mirror factor", (mx, my - 450))
            m_math.operation = "MULTIPLY_ADD"
            m_math.inputs[1].default_value = -2.0
            m_math.inputs[2].default_value = 1.0
            links.new(group_input.outputs[MIRROR], m_math.inputs[0])
            m_xyz = _new_node(group, "ShaderNodeCombineXYZ", "mirror_xyz", "Mirror axis", (mx + 200, my - 450))
            m_xyz.inputs["X"].default_value = 1.0
            m_xyz.inputs["Z"].default_value = 1.0
            links.new(m_math.outputs["Value"], m_xyz.inputs["Y"])
            flip = _new_node(group, "ShaderNodeVectorMath", "mirror_flip", "Mirror", (mx + 200, my - 250))
            flip.operation = "MULTIPLY"
            links.new(src, flip.inputs[0])
            links.new(m_xyz.outputs["Vector"], flip.inputs[1])
            links.new(flip.outputs["Vector"], vec_link.to_socket)  # replaces the Mapping -> Environment link

    group["ph_hdri_version"] = VERSION

    if added:
        for node in _group_instances(group):
            for name in added:
                socket = node.inputs.get(name)
                if socket is not None:
                    socket.default_value = DEFAULTS[name]
    return True


def upgrade_world(world):
    """upgrade_group() for the group of a world. False if the world has no group or it is linked."""
    ok, _ = check_editable(world)
    return ok and upgrade_group(find_group(world))


# --- Reading and writing -------------------------------------------------------------------------------------


def get_value(world, name):
    """Current value of a control. Never writes: before the upgrade the new controls read their defaults."""
    node = find_group_node(world)
    if node is None:
        return DEFAULTS[name]
    socket = node.inputs.get(name)
    if socket is None:
        return DEFAULTS[name]
    return bool(socket.default_value) if name == MIRROR else float(socket.default_value)


def set_value(world, name, value):
    """Set a control, upgrading the world's group first if a new control needs inputs it does not have yet.
    Returns True on success; False, changing nothing, if the world is linked or has no usable group."""
    ok, _ = check_editable(world)
    if not ok:
        return False
    node = find_group_node(world)
    if name in NEW_CONTROLS and node.inputs.get(name) is None:
        if not upgrade_group(node.node_tree):
            return False
    socket = node.inputs.get(name)
    if socket is None:
        return False
    if name == MIRROR:
        socket.default_value = bool(value)
    else:
        lo, hi = RANGES[name]
        socket.default_value = min(max(float(value), lo), hi)
    return True


def reset(world):
    """Set all seven controls to their defaults. Does not upgrade a world that has not been upgraded: its new
    controls are at their defaults already. Returns False if the world is linked or has no usable group."""
    ok, _ = check_editable(world)
    if not ok:
        return False
    node = find_group_node(world)
    for name in CONTROLS:
        socket = node.inputs.get(name)
        if socket is not None:
            socket.default_value = DEFAULTS[name]
    return True


def is_default(world):
    """True when every control reads its default (the Reset button's enabled state)."""
    return all(get_value(world, name) == DEFAULTS[name] for name in CONTROLS)
