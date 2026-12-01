"""Read a material's node tree and add the few nodes the texture controls need (panels_and_controls_spec 4.1-4.3).

The node tree is the only state: nothing is stored anywhere else, and a tree touched by this module is an ordinary
tree that works without the add-on. analyse() recognises trees made by any version of the add-on (they are just the
server's trees) and says, per control, whether it can be used and, if not, why. Nodes are only added by the inject_*
functions, which tex_controls calls when a control is first changed. Injected nodes are tagged with node["ph_ctrl"]
(their role) and node["ph_ver"], named "PH <Role>", and found again by tag, then by name.

Pure bpy: no imports from the rest of the add-on, so it can be used from any script or test.
"""

import bpy
from dataclasses import dataclass, field
from typing import Optional

# --- Tags -----------------------------------------------------------------------------------------------------

TAG = "ph_ctrl"  # node custom property: the role of an injected node
VERSION_KEY = "ph_ver"  # node custom property: version of the scheme that injected it
VERSION = 1

ROLE_COLOR = "color"  # Hue/Saturation/Value: brightness + saturation
ROLE_TINT = "tint"  # Mix (Multiply): tint
ROLE_ROUGHNESS = "roughness"  # Math (Multiply): roughness multiplier
ROLES = {
    ROLE_COLOR: ("PH Color Adjust", "Color Adjust (Poly Haven)"),
    ROLE_TINT: ("PH Tint", "Tint (Poly Haven)"),
    ROLE_ROUGHNESS: ("PH Roughness", "Roughness (Poly Haven)"),
}

# Box mapping (WP5, utils/box_mapping.py builds these): the chain that feeds the Mapping node and the bump that
# stands in for the Normal Map. Same tag key, separate registry: remove_injected() only handles the colour roles.
ROLE_BOX_COORDS = "box_coords"  # Texture Coordinate (Object) or Geometry (Position)
ROLE_BOX_TRANSFORM = "box_transform"  # Vector Transform, World -> Object (World Box only)
ROLE_BOX_SCALE = "box_scale"  # Attribute (Object, "scale")
ROLE_BOX_MULTIPLY = "box_multiply"  # Vector Math Multiply: coordinates x object scale
ROLE_BOX_BUMP = "box_bump"  # Bump from the height map
BOX_ROLES = {
    ROLE_BOX_COORDS: ("PH Box Coords", "Box Coords (Poly Haven)"),
    ROLE_BOX_TRANSFORM: ("PH Box Transform", "Box Transform (Poly Haven)"),
    ROLE_BOX_SCALE: ("PH Box Scale", "Box Scale (Poly Haven)"),
    ROLE_BOX_MULTIPLY: ("PH Box Multiply", "Box Multiply (Poly Haven)"),
    ROLE_BOX_BUMP: ("PH Box Bump", "Box Bump (Poly Haven)"),
}
ALL_ROLES = {**ROLES, **BOX_ROLES}

# Values remembered on the existing nodes the controls change, so Reset can put them back. Written on first change.
KEY_LINK_TO = "ph_link_to"  # on a Normal Map / Displacement node we unlinked: "<node name>|<socket identifier>"
KEY_UV_SCALE = "ph_uv_scale"  # on the Mapping node: its Scale as imported (box mapping reuses this key)
KEY_UV_ROTATION = "ph_uv_rotation"  # on the Mapping node: its Rotation as imported
KEY_DEFAULT_SCALE = "ph_default_scale"  # on the Displacement node: its Scale as imported
KEY_DEFAULT_METHOD = "ph_default_method"  # on the Displacement node: material.displacement_method as imported
KEY_DEFAULT_STRENGTH = "ph_default_strength"  # on a Normal Map node: its Strength as imported
KEY_UV_FROM = "ph_uv_from"  # on the Mapping node, in box mode: the output that fed its Vector, "<node name>|<identifier>"
KEY_PRE_BOX_SCALE = "ph_prebox_scale"  # on the Mapping node, in box mode: its Scale in UV mode
KEY_PRE_BOX_ROTATION = "ph_prebox_rotation"  # on the Mapping node, in box mode: its Rotation in UV mode
KEY_PRE_BOX_BLEND = "ph_prebox_blend"  # on an Image node, in box mode: its projection_blend in UV mode
KEY_PRE_BOX_NORMAL = "ph_prebox_normal"  # on a Normal Map node unlinked for a box mode that has no bump to replace it
REMEMBERED_KEYS = (
    KEY_LINK_TO,
    KEY_UV_SCALE,
    KEY_UV_ROTATION,
    KEY_DEFAULT_SCALE,
    KEY_DEFAULT_METHOD,
    KEY_DEFAULT_STRENGTH,
    KEY_UV_FROM,
    KEY_PRE_BOX_SCALE,
    KEY_PRE_BOX_ROTATION,
    KEY_PRE_BOX_BLEND,
    KEY_PRE_BOX_NORMAL,
)

# --- Controls and why they may be unavailable -----------------------------------------------------------------

TILING = "tiling"
ROTATION = "rotation"
SURFACE_MODE = "surface_mode"
DISPLACEMENT_SCALE = "displacement_scale"
NORMAL_STRENGTH = "normal_strength"
BRIGHTNESS = "brightness"
SATURATION = "saturation"
TINT = "tint"
ROUGHNESS = "roughness"
PROJECTION = "projection"
SIZE = "size"
BOX_BLEND = "box_blend"
CONTROLS = (
    PROJECTION,
    SIZE,
    BOX_BLEND,
    TILING,
    ROTATION,
    SURFACE_MODE,
    DISPLACEMENT_SCALE,
    NORMAL_STRENGTH,
    BRIGHTNESS,
    SATURATION,
    TINT,
    ROUGHNESS,
)

UV = "UV"  # the values PROJECTION takes
BOX = "BOX"
WORLD_BOX = "WORLD_BOX"
PROJECTIONS = (UV, BOX, WORLD_BOX)

NORMAL = "NORMAL"
BOTH = "BOTH"
DISPLACEMENT = "DISPLACEMENT"

REASON_LINKED = "Linked: use Append to adjust"
REASON_NO_NODES = "Material has no nodes"
REASON_NO_BSDF = "Material has no single Principled BSDF"
REASON_NO_MAPPING = "Mapping node missing or duplicated"
REASON_BOX = "Box mapping is active"
REASON_NO_NORMAL = "This material has no normal map"
REASON_NO_DISPLACEMENT = "This material has no displacement map"
REASON_NO_DETAIL = "This material has no normal or displacement map"
REASON_HAND_EDITED = "Edited by hand"
REASON_NO_UV = "Mapping is not fed by UV coordinates"
REASON_NO_REAL_SCALE = "This material has no real-world size"
REASON_BOX_NO_HEIGHT = "No height map: box mapping loses normal detail"


def socket_by_id(sockets, identifier):
    """A socket by identifier (the Mix node's inputs share names across data types, so names are ambiguous)."""
    return next(s for s in sockets if s.identifier == identifier)


# --- Graph helpers --------------------------------------------------------------------------------------------


class Graph:
    """Links of a node tree indexed by socket, built once. Muted and invalid links count as absent."""

    def __init__(self, node_tree):
        self.node_tree = node_tree
        self._into = {}
        self._outof = {}
        for link in node_tree.links:
            if link.is_muted or not link.is_valid:
                continue
            self._into[self._key(link.to_socket)] = link
            self._outof.setdefault(self._key(link.from_socket), []).append(link)

    @staticmethod
    def _key(socket):
        return (socket.node.name, socket.is_output, socket.identifier)

    def link_into(self, socket):
        return self._into.get(self._key(socket))

    def links_from(self, socket):
        return self._outof.get(self._key(socket), [])

    def is_linked(self, socket):
        return self._key(socket) in (self._outof if socket.is_output else self._into)

    def source(self, socket):
        """The output socket feeding this input, looking through Reroute nodes. None if unlinked."""
        seen = set()
        while True:
            link = self.link_into(socket)
            if link is None:
                return None
            origin = link.from_socket
            if origin.node.type != "REROUTE" or origin.node.name in seen:
                return origin
            seen.add(origin.node.name)
            socket = origin.node.inputs[0]

    def destinations(self, socket):
        """Every input socket this output feeds, looking through Reroute nodes."""
        found, seen, todo = [], set(), [socket]
        while todo:
            for link in self.links_from(todo.pop()):
                target = link.to_socket
                if target.node.type == "REROUTE":
                    if target.node.name not in seen:
                        seen.add(target.node.name)
                        todo.append(target.node.outputs[0])
                else:
                    found.append(target)
        return found


# --- Tags -----------------------------------------------------------------------------------------------------


def find_injected(node_tree, role):
    """The node we injected for this role: by tag first, then by name. None if there is none."""
    for node in node_tree.nodes:
        if node.get(TAG) == role:
            return node
    return node_tree.nodes.get(ALL_ROLES[role][0])


def injected_nodes(node_tree):
    """Every node carrying our tag (a role we know), in tree order."""
    return [n for n in node_tree.nodes if n.get(TAG) in ROLES]


def tag(node, role):
    node[TAG] = role
    node[VERSION_KEY] = VERSION
    node.name = ALL_ROLES[role][0]
    node.label = ALL_ROLES[role][1]


def remember(node, key, value):
    """Store a value on an existing node the first time it is changed (never overwrites)."""
    if key not in node:
        node[key] = value


def link_to_string(socket):
    return f"{socket.node.name}|{socket.identifier}"


def socket_from_string(node_tree, text):
    """The input socket named by a KEY_LINK_TO value, or None if the node or socket is gone."""
    name, _, identifier = (text or "").partition("|")
    node = node_tree.nodes.get(name)
    if node is None:
        return None
    return next((s for s in node.inputs if s.identifier == identifier), None)


def unlink_detail(info, node, target):
    """Disconnect a Normal Map / Displacement node from what it feeds, remembering where it went. `target` is the
    socket it must reach (the link may end at a reroute that leads on to it)."""
    graph = info.graph
    output = next(s for s in node.outputs if s.enabled)
    for link in list(graph.links_from(output)):
        end = link.to_socket
        reached = graph.destinations(end.node.outputs[0]) if end.node.type == "REROUTE" else [end]
        if target in reached:
            remember(node, KEY_LINK_TO, link_to_string(end))
            graph.node_tree.links.remove(link)
            return


def relink_detail(info, node):
    socket = socket_from_string(info.graph.node_tree, node.get(KEY_LINK_TO))
    if socket is None or info.graph.is_linked(socket):
        return False
    info.graph.node_tree.links.new(next(s for s in node.outputs if s.enabled), socket)
    del node[KEY_LINK_TO]
    return True


def real_size(material):
    """The asset's real size in metres (width, height) from its "Real Scale (mm)" property; None if it has none."""
    try:
        width, height = (float(v) / 1000.0 for v in material["Real Scale (mm)"][:2])
    except (KeyError, TypeError, ValueError):
        return None
    return (width, height) if width > 0 and height > 0 else None


def is_modified(node_tree) -> bool:
    """True if this module has changed anything in the tree (injected nodes or remembered values)."""
    if node_tree is None:
        return False
    return any(n.get(TAG) in ALL_ROLES or any(k in n for k in REMEMBERED_KEYS) for n in node_tree.nodes)


# --- Analysis -------------------------------------------------------------------------------------------------


@dataclass
class TreeInfo:
    material: Optional[bpy.types.Material] = None
    graph: Optional[Graph] = None
    output: Optional[bpy.types.Node] = None
    bsdf: Optional[bpy.types.Node] = None  # the single Principled BSDF reached from the output's Surface
    base_src: Optional[bpy.types.NodeSocket] = None  # what feeds Base Color, skipping our nodes (None: a constant)
    rough_src: Optional[bpy.types.NodeSocket] = None  # same for Roughness
    mapping: Optional[bpy.types.Node] = None  # the one Mapping node whose output reaches image Vector inputs
    images: list = field(default_factory=list)  # Image Texture nodes downstream of `mapping`
    uv_src: Optional[bpy.types.NodeSocket] = None  # what feeds Mapping.Vector
    box: bool = False  # some image downstream of the Mapping uses Box projection
    projection: Optional[str] = None  # UV, BOX or WORLD_BOX; None when unavailable (see reasons[PROJECTION])
    box_nodes: dict = field(default_factory=dict)  # box role -> tagged node, whether or not it is wired as expected
    normal_maps: list = field(default_factory=list)  # every Normal Map node in the tree
    normal_map: Optional[bpy.types.Node] = None  # the one wired (or remembered as wired) to the BSDF Normal
    normal_linked: bool = False
    displacement: Optional[bpy.types.Node] = None  # the Displacement node wired (or remembered) to the output
    displacement_linked: bool = False
    disp_image: Optional[bpy.types.Node] = None  # Image Texture feeding the Displacement Height
    injected: dict = field(default_factory=dict)  # role -> tagged node, whether or not it is wired as expected
    wired: dict = field(default_factory=dict)  # role -> True if that node is wired as we injected it
    reasons: dict = field(default_factory=dict)  # control -> why it is unavailable (absent: available)

    def available(self, control) -> bool:
        return control not in self.reasons

    def reason(self, control) -> str:
        return self.reasons.get(control, "")

    def surface_modes(self) -> list:
        """Modes SURFACE_MODE can be set to: NORMAL needs a normal map, DISPLACEMENT a displacement map."""
        if SURFACE_MODE in self.reasons:
            return []
        has_normal, has_disp = self.normal_map is not None, self.displacement is not None
        if has_normal and has_disp:
            return [NORMAL, BOTH, DISPLACEMENT]
        return [NORMAL] if has_normal else [DISPLACEMENT]

    def surface_mode(self):
        """Current mode from the links: NORMAL, BOTH or DISPLACEMENT; None if neither map is linked."""
        n, d = self.normal_linked, self.displacement_linked
        return BOTH if n and d else NORMAL if n else DISPLACEMENT if d else None


def _active_output(nodes):
    outputs = [n for n in nodes if n.type == "OUTPUT_MATERIAL"]
    if not outputs:
        return None
    for target in ("ALL", "CYCLES", "EEVEE"):
        for node in outputs:
            if node.is_active_output and node.target == target:
                return node
    return next((n for n in outputs if n.is_active_output), outputs[0])


def _find_bsdfs(graph, output):
    """Principled BSDFs reached from the output's Surface through Mix / Add Shader nodes and reroutes."""
    found, seen, todo = [], set(), [output.inputs["Surface"]]
    while todo:
        origin = graph.source(todo.pop())
        if origin is None or origin.node.name in seen:
            continue
        node = origin.node
        seen.add(node.name)
        if node.type == "BSDF_PRINCIPLED":
            found.append(node)
        elif node.type in ("MIX_SHADER", "ADD_SHADER"):
            todo.extend(s for s in node.inputs if s.type == "SHADER")
    return found


def _source_through_ours(graph, socket, passthrough):
    """What feeds `socket`, skipping nodes of ours: `passthrough` maps node name -> the input to look at next."""
    seen = set()
    while True:
        origin = graph.source(socket)
        if origin is None or origin.node.name in seen or origin.node.name not in passthrough:
            return origin
        seen.add(origin.node.name)
        socket = passthrough[origin.node.name]


def _check_wiring(info):
    """For each injected node: is its output wired into the tree as we would have wired it?"""
    graph, bsdf = info.graph, info.bsdf
    if bsdf is None:
        return
    base, rough = bsdf.inputs["Base Color"], bsdf.inputs["Roughness"]
    color, tint, rough_node = (info.injected.get(r) for r in (ROLE_COLOR, ROLE_TINT, ROLE_ROUGHNESS))

    def feeds_socket(node, output_id, *sockets):
        outputs = [s for s in node.outputs if s.identifier == output_id]
        if not outputs:
            return False
        return any(d == s for d in graph.destinations(outputs[0]) for s in sockets)

    if color is not None:
        targets = [base]
        if tint is not None:
            targets.append(next(s for s in tint.inputs if s.identifier == "A_Color"))
        info.wired[ROLE_COLOR] = color.type == "HUE_SAT" and feeds_socket(color, "Color", *targets)
    if tint is not None:
        info.wired[ROLE_TINT] = (
            tint.type == "MIX"
            and tint.data_type == "RGBA"
            and tint.blend_type == "MULTIPLY"
            and feeds_socket(tint, "Result_Color", base)
        )
    if rough_node is not None:
        info.wired[ROLE_ROUGHNESS] = (
            rough_node.type == "MATH" and rough_node.operation == "MULTIPLY" and feeds_socket(rough_node, "Value", rough)
        )


def _detail_map(graph, nodes, node_type, target_socket):
    """The Normal Map / Displacement node wired to `target_socket` (looking through reroutes), or, failing that, one
    we unlinked (remembered in KEY_LINK_TO, with that socket still free). Returns (node, linked, hand_edited)."""
    wired = None
    for node in nodes:
        if node.type == node_type and any(
            d.node == target_socket.node and d.identifier == target_socket.identifier
            for out in node.outputs
            for d in graph.destinations(out)
        ):
            wired = node
            break
    if wired is not None:
        return wired, True, False
    for node in nodes:
        if node.type == node_type and KEY_LINK_TO in node:
            socket = socket_from_string(graph.node_tree, node[KEY_LINK_TO])
            if socket is not None and not graph.is_linked(socket):
                return node, False, False
            return None, False, True  # remembered, but the place it went back to is gone or taken
    return None, False, False


def _box_kind(info):
    """BOX or WORLD_BOX if the box chain, the images and the bump are wired exactly as box_mapping builds them, else
    None. Object: Texture Coordinate.Object x scale. World: Geometry.Position -> Vector Transform -> x scale."""
    graph, nodes = info.graph, info.box_nodes
    coords, scale, mul = (nodes.get(r) for r in (ROLE_BOX_COORDS, ROLE_BOX_SCALE, ROLE_BOX_MULTIPLY))
    if coords is None or scale is None or mul is None or any(img.projection != "BOX" for img in info.images):
        return None

    def fed_by(socket, node, identifier):
        origin = graph.source(socket)
        return origin is not None and origin.node == node and origin.identifier == identifier

    if not fed_by(info.mapping.inputs["Vector"], mul, "Vector"):
        return None
    if mul.type != "VECT_MATH" or mul.operation != "MULTIPLY" or not fed_by(mul.inputs[1], scale, "Vector"):
        return None
    if scale.type != "ATTRIBUTE" or scale.attribute_type != "OBJECT" or scale.attribute_name != "scale":
        return None
    transform = nodes.get(ROLE_BOX_TRANSFORM)
    if transform is None:
        kind = BOX if coords.type == "TEX_COORD" and fed_by(mul.inputs[0], coords, "Object") else None
    else:
        kind = (
            WORLD_BOX
            if transform.type == "VECT_TRANSFORM"
            and (transform.vector_type, transform.convert_from, transform.convert_to) == ("VECTOR", "WORLD", "OBJECT")
            and coords.type == "NEW_GEOMETRY"
            and fed_by(mul.inputs[0], transform, "Vector")
            and fed_by(transform.inputs["Vector"], coords, "Position")
            else None
        )
    bump = nodes.get(ROLE_BOX_BUMP)
    if kind is not None and bump is not None:
        height = graph.source(bump.inputs["Height"])
        if bump.type != "BUMP" or info.disp_image is None or height is None or height.node != info.disp_image:
            return None
    return kind


def _analyse_projection(info):
    """Set info.projection (UV, BOX, WORLD_BOX or None) and the reasons of the three box mapping controls."""
    reasons = info.reasons
    controls = (PROJECTION, SIZE, BOX_BLEND)
    if info.mapping is None:
        reasons.update({c: REASON_NO_MAPPING for c in controls})
        return
    nodes = info.box_nodes = {r: n for r in BOX_ROLES if (n := find_injected(info.graph.node_tree, r)) is not None}
    problem = ""
    if nodes or KEY_UV_FROM in info.mapping or info.box:
        info.projection = _box_kind(info)
        problem = "" if info.projection else REASON_HAND_EDITED
    else:
        source = info.uv_src
        if source is not None and (source.node.type == "UVMAP" or (source.node.type == "TEX_COORD" and source.identifier == "UV")):
            info.projection = UV
        else:
            problem = REASON_NO_UV
    for control in controls:
        if problem:
            reasons[control] = problem
    if not problem and real_size(info.material) is None:
        reasons[SIZE] = REASON_NO_REAL_SCALE


def analyse(material) -> TreeInfo:
    """Recognise the node tree of `material` and say which controls can be used. Never changes anything."""
    info = TreeInfo(material=material)
    tree = getattr(material, "node_tree", None)
    if tree is None:
        info.reasons = {c: REASON_NO_NODES for c in CONTROLS}
        return info
    if getattr(material, "library", None) is not None or getattr(material, "override_library", None) is not None:
        info.reasons = {c: REASON_LINKED for c in CONTROLS}
        return info

    info.graph = graph = Graph(tree)
    nodes = list(tree.nodes)
    for role in ROLES:
        node = find_injected(tree, role)
        if node is not None:
            info.injected[role] = node
    info.output = _active_output(nodes)
    reasons = info.reasons

    # Principled BSDF: colour and roughness
    bsdfs = _find_bsdfs(graph, info.output) if info.output is not None else []
    if len(bsdfs) == 1:
        info.bsdf = bsdfs[0]
        color, tint, rough_node = (info.injected.get(r) for r in (ROLE_COLOR, ROLE_TINT, ROLE_ROUGHNESS))
        passthrough = {}
        if tint is not None and tint.type == "MIX":
            passthrough[tint.name] = socket_by_id(tint.inputs, "A_Color")
        if color is not None and color.type == "HUE_SAT":
            passthrough[color.name] = color.inputs["Color"]
        info.base_src = _source_through_ours(graph, info.bsdf.inputs["Base Color"], passthrough)
        passthrough = {rough_node.name: rough_node.inputs[0]} if rough_node is not None and rough_node.type == "MATH" else {}
        info.rough_src = _source_through_ours(graph, info.bsdf.inputs["Roughness"], passthrough)
        _check_wiring(info)
        for control, role in (
            (BRIGHTNESS, ROLE_COLOR),
            (SATURATION, ROLE_COLOR),
            (TINT, ROLE_TINT),
            (ROUGHNESS, ROLE_ROUGHNESS),
        ):
            if role in info.injected and not info.wired.get(role):
                reasons[control] = REASON_HAND_EDITED
    else:
        for control in (BRIGHTNESS, SATURATION, TINT, ROUGHNESS):
            reasons[control] = REASON_NO_BSDF

    # Mapping: the one Mapping node feeding images
    candidates = []
    for node in nodes:
        if node.type == "MAPPING":
            images = [
                d.node
                for d in graph.destinations(node.outputs["Vector"])
                if d.node.type == "TEX_IMAGE" and d.identifier == "Vector"
            ]
            if images:
                candidates.append((node, images))
    if len(candidates) == 1:
        info.mapping, info.images = candidates[0][0], list(dict.fromkeys(candidates[0][1]))
        info.uv_src = graph.source(info.mapping.inputs["Vector"])
        info.box = any(img.projection != "FLAT" for img in info.images)
        if info.box:
            reasons[TILING] = reasons[ROTATION] = REASON_BOX
    else:
        reasons[TILING] = reasons[ROTATION] = REASON_NO_MAPPING

    # Displacement, then the projection (the bump needs the height image), then the normal map
    info.normal_maps = [n for n in nodes if n.type == "NORMAL_MAP"]
    n_edited = d_edited = False
    if info.output is not None:
        info.displacement, info.displacement_linked, d_edited = _detail_map(
            graph, nodes, "DISPLACEMENT", info.output.inputs["Displacement"]
        )
    if info.displacement is not None:
        info.disp_image = getattr(graph.source(info.displacement.inputs["Height"]), "node", None)
        if info.disp_image is not None and info.disp_image.type != "TEX_IMAGE":
            info.disp_image = None
    _analyse_projection(info)
    if info.bsdf is not None:
        if info.projection in (BOX, WORLD_BOX):  # the bump stands in for the Normal Map
            bump = info.box_nodes.get(ROLE_BOX_BUMP)
            info.normal_map, info.normal_linked, n_edited = _detail_map(
                graph, [bump] if bump is not None else [], "BUMP", info.bsdf.inputs["Normal"]
            )
        else:
            info.normal_map, info.normal_linked, n_edited = _detail_map(
                graph, info.normal_maps, "NORMAL_MAP", info.bsdf.inputs["Normal"]
            )
    if n_edited or d_edited:
        reasons[SURFACE_MODE] = REASON_HAND_EDITED
    elif info.normal_map is None and info.displacement is None:
        reasons[SURFACE_MODE] = REASON_NO_DETAIL
    if info.displacement is None:
        reasons[DISPLACEMENT_SCALE] = REASON_NO_DISPLACEMENT
    if not info.normal_maps:
        reasons[NORMAL_STRENGTH] = REASON_NO_NORMAL
    elif info.projection in (BOX, WORLD_BOX) and ROLE_BOX_BUMP not in info.box_nodes:
        reasons[NORMAL_STRENGTH] = REASON_BOX_NO_HEIGHT
    return info


# --- Injection ------------------------------------------------------------------------------------------------


def _place(node, near, dx, dy=0.0):
    """Put a new node to the left of the node it feeds (never parented to a frame)."""
    x, y = getattr(near, "location_absolute", near.location)
    node.location = (x - dx, y + dy)


def _insert_before(info, node, in_socket, out_socket, target):
    """Wire `node` between whatever feeds `target` and `target`. (An unlinked target's constant has already been
    copied onto the new node's input by the caller, so the look is unchanged.)"""
    tree = info.graph.node_tree
    link = info.graph.link_into(target)
    if link is not None:
        origin = link.from_socket
        tree.links.remove(link)
        tree.links.new(origin, in_socket)
    tree.links.new(out_socket, target)


def inject_color(info):
    """Add the Hue/Saturation/Value node between the base-colour source (and any tint node) and the BSDF."""
    nodes = info.graph.node_tree.nodes
    node = nodes.new("ShaderNodeHueSaturation")
    tag(node, ROLE_COLOR)
    tint = info.injected.get(ROLE_TINT)
    target = socket_by_id(tint.inputs, "A_Color") if tint is not None and info.wired.get(ROLE_TINT) else info.bsdf.inputs["Base Color"]
    if target.type == "RGBA" and not info.graph.is_linked(target):
        node.inputs["Color"].default_value = target.default_value
    _insert_before(info, node, node.inputs["Color"], node.outputs["Color"], target)
    _place(node, target.node, 220 if target.node is info.bsdf else 440, -120)
    return node


def inject_tint(info):
    """Add the Multiply Mix node between the colour node (or the base-colour source) and the BSDF Base Color."""
    nodes = info.graph.node_tree.nodes
    node = nodes.new("ShaderNodeMix")
    node.data_type = "RGBA"
    node.blend_type = "MULTIPLY"
    node.clamp_result = False
    tag(node, ROLE_TINT)
    socket_by_id(node.inputs, "Factor_Float").default_value = 1.0
    socket_by_id(node.inputs, "B_Color").default_value = (1.0, 1.0, 1.0, 1.0)
    target = info.bsdf.inputs["Base Color"]
    if not info.graph.is_linked(target):
        socket_by_id(node.inputs, "A_Color").default_value = target.default_value
    _insert_before(info, node, socket_by_id(node.inputs, "A_Color"), socket_by_id(node.outputs, "Result_Color"), target)
    _place(node, info.bsdf, 220, -120)
    return node


def inject_roughness(info):
    """Add the Multiply Math node between the roughness source and the BSDF Roughness."""
    nodes = info.graph.node_tree.nodes
    node = nodes.new("ShaderNodeMath")
    node.operation = "MULTIPLY"
    node.use_clamp = True
    tag(node, ROLE_ROUGHNESS)
    node.inputs[1].default_value = 1.0
    target = info.bsdf.inputs["Roughness"]
    if not info.graph.is_linked(target):
        node.inputs[0].default_value = target.default_value
    _insert_before(info, node, node.inputs[0], node.outputs[0], target)
    _place(node, info.bsdf, 220, -360)
    return node


INJECTORS = {ROLE_COLOR: inject_color, ROLE_TINT: inject_tint, ROLE_ROUGHNESS: inject_roughness}

# input / output socket identifiers of each role's node that are bypassed when it is removed
_THROUGH = {ROLE_COLOR: ("Color", "Color"), ROLE_TINT: ("A_Color", "Result_Color"), ROLE_ROUGHNESS: ("Value", "Value")}


def remove_injected(node_tree):
    """Remove every injected node, reconnecting whatever fed it to whatever it fed (original links restored
    exactly; an unlinked socket stays unlinked and keeps its own constant). Returns the number removed."""
    removed = 0
    for node in injected_nodes(node_tree):
        role = node.get(TAG)
        in_id, out_id = _THROUGH[role]
        in_socket = next((s for s in node.inputs if s.identifier == in_id), None)
        out_socket = next((s for s in node.outputs if s.identifier == out_id), None)
        origin = None
        if in_socket is not None:
            origin = next((link.from_socket for link in node_tree.links if link.to_socket == in_socket), None)
        targets = [link.to_socket for link in node_tree.links if out_socket is not None and link.from_socket == out_socket]
        node_tree.nodes.remove(node)
        if origin is not None:
            for target in targets:
                node_tree.links.new(origin, target)
        removed += 1
    return removed
