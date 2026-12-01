"""Box mapping for textures: Blender's native Box projection, sized in metres (panels_and_controls_spec 4.4).

Box mapping makes a texture independent of the mesh's UVs: it is projected onto the object along its three axes,
at the asset's real-world size. Two flavours, both ordinary nodes in the material:

    BOX        Texture Coordinate.Object x Attribute(Object, "scale") -> Mapping.Vector. The texture sticks to the
               object (it moves and rotates with it) and keeps its real size whatever the object's scale.
    WORLD_BOX  Geometry.Position -> Vector Transform (World to Object, as a direction) x Attribute(Object, "scale")
               -> Mapping.Vector. That is R^-1 P: the texture is anchored in the world (move the object and it slides
               over the texture), but the projection axes follow the object's rotation. Plain world Position is not
               an option: Blender's Box projection picks the axis from the object-space normal, so any rotated
               object would streak.

The Mapping node stays and holds the size (Scale = 1/W, 1/W, 1/H metres). Every image downstream of it is switched to
Box projection with a blend. A tangent-space normal map is wrong under box projection (its tangents come from the UV
map), so it is unlinked and a Bump node fed by the height image's colour takes over the BSDF Normal; its Strength
follows the Normal Strength control and its Distance the displacement scale. Materials with no height image get no
normal detail while in box mode.

Switching back to UV restores the tree exactly: the Mapping's input link, Scale and Rotation, every image's
projection and blend, and the normal map's link. What is needed for that is stored on the nodes (tex_tree.KEY_*).
Called from tex_controls; pure bpy plus tex_tree.
"""

from . import tex_tree as tree
from .tex_tree import (
    BOX,
    KEY_LINK_TO,
    KEY_PRE_BOX_BLEND,
    KEY_PRE_BOX_NORMAL,
    KEY_PRE_BOX_ROTATION,
    KEY_PRE_BOX_SCALE,
    KEY_UV_FROM,
    PROJECTIONS,
    ROLE_BOX_BUMP,
    ROLE_BOX_COORDS,
    ROLE_BOX_MULTIPLY,
    ROLE_BOX_SCALE,
    ROLE_BOX_TRANSFORM,
    UV,
    WORLD_BOX,
)

DEFAULT_BLEND = 0.2
EPSILON = 1e-6
BOX_PROJECTIONS = (BOX, WORLD_BOX)
_CHAIN_ROLES = (ROLE_BOX_COORDS, ROLE_BOX_TRANSFORM, ROLE_BOX_SCALE, ROLE_BOX_MULTIPLY)


def default_size(material):
    """The asset's real width in metres (what Size defaults to); None if the material has no real size."""
    size = tree.real_size(material)
    return size[0] if size else None


def _scale_for(material, size):
    """Mapping Scale for a width of `size` metres: horizontal axes 1/W, vertical axis 1/H (H keeps the asset's aspect)."""
    real = tree.real_size(material)
    aspect = real[1] / real[0] if real else 1.0
    return (1.0 / size, 1.0 / size, 1.0 / (size * aspect))


def _new(nodes, idname, role, near, dx, dy=0.0):
    node = nodes.new(idname)
    tree.tag(node, role)
    x, y = getattr(near, "location_absolute", near.location)
    node.location = (x - dx, y + dy)
    return node


def _build_coords(info, kind):
    """The coordinate source of the chain: Object coordinates, or Position through a World to Object transform."""
    nodes, links = info.graph.node_tree.nodes, info.graph.node_tree.links
    mapping, mul = info.mapping, info.box_nodes[ROLE_BOX_MULTIPLY]
    if kind == BOX:
        coords = _new(nodes, "ShaderNodeTexCoord", ROLE_BOX_COORDS, mapping, 640)
        links.new(coords.outputs["Object"], mul.inputs[0])
        info.box_nodes[ROLE_BOX_COORDS] = coords
        return
    coords = _new(nodes, "ShaderNodeNewGeometry", ROLE_BOX_COORDS, mapping, 860)
    transform = _new(nodes, "ShaderNodeVectorTransform", ROLE_BOX_TRANSFORM, mapping, 640, 60)
    transform.vector_type = "VECTOR"  # a direction: no translation, so the position stays world-anchored
    transform.convert_from, transform.convert_to = "WORLD", "OBJECT"
    links.new(coords.outputs["Position"], transform.inputs["Vector"])  # not [0]: 5.3 put LightIndex first
    links.new(transform.outputs[0], mul.inputs[0])
    info.box_nodes[ROLE_BOX_COORDS], info.box_nodes[ROLE_BOX_TRANSFORM] = coords, transform


def _remove_roles(info, roles):
    nodes = info.graph.node_tree.nodes
    for role in roles:
        node = info.box_nodes.pop(role, None)
        if node is not None:
            nodes.remove(node)


def _bump_values(info):
    """(strength, distance) for the bump: the normal map's strength and the displacement scale."""
    strength = info.normal_maps[0].inputs["Strength"].default_value if info.normal_maps else 1.0
    distance = info.displacement.inputs["Scale"].default_value if info.displacement is not None else 0.03
    return strength, distance


def sync_bump(info):
    """Make the bump follow the Normal Strength and Displacement controls (a no-op outside box mode)."""
    bump = info.box_nodes.get(ROLE_BOX_BUMP) if info.projection in BOX_PROJECTIONS else None
    if bump is None:
        return
    strength, distance = _bump_values(info)
    bump.inputs["Strength"].default_value = strength
    bump.inputs["Distance"].default_value = distance


# --- UV -> box ------------------------------------------------------------------------------------------------


def _enter(info, kind):
    material, mapping = info.material, info.mapping
    node_tree = info.graph.node_tree
    nodes, links = node_tree.nodes, node_tree.links
    # Everything that depends on the old wiring is read before anything changes
    uv_link = info.graph.link_into(mapping.inputs["Vector"])
    uv_from = tree.link_to_string(uv_link.from_socket)
    normal, normal_linked = info.normal_map, info.normal_linked
    normal_socket = info.bsdf.inputs["Normal"] if info.bsdf is not None else None
    height = info.graph.source(info.displacement.inputs["Height"]) if info.disp_image is not None else None
    strength, distance = _bump_values(info)
    size = default_size(material) or 1.0

    # The Mapping node: remember how it was, then take its input from the chain and size it in metres
    mapping[KEY_UV_FROM] = uv_from
    mapping[KEY_PRE_BOX_SCALE] = tuple(mapping.inputs["Scale"].default_value)
    mapping[KEY_PRE_BOX_ROTATION] = tuple(mapping.inputs["Rotation"].default_value)
    mul = _new(nodes, "ShaderNodeVectorMath", ROLE_BOX_MULTIPLY, mapping, 200)
    mul.operation = "MULTIPLY"
    scale = _new(nodes, "ShaderNodeAttribute", ROLE_BOX_SCALE, mapping, 420, -180)
    scale.attribute_type, scale.attribute_name = "OBJECT", "scale"
    info.box_nodes[ROLE_BOX_MULTIPLY], info.box_nodes[ROLE_BOX_SCALE] = mul, scale
    links.new(scale.outputs["Vector"], mul.inputs[1])
    _build_coords(info, kind)
    links.new(mul.outputs["Vector"], mapping.inputs["Vector"])  # replaces the link from the UV source
    mapping.inputs["Scale"].default_value = _scale_for(material, size)
    mapping.inputs["Rotation"].default_value = (0.0, 0.0, 0.0)  # texture rotation is UV-only

    for image in info.images:
        image[KEY_PRE_BOX_BLEND] = image.projection_blend
        image.projection = "BOX"
        image.projection_blend = DEFAULT_BLEND

    # Normals: the bump replaces the normal map (linked only if the normal map was)
    if normal is None or normal_socket is None:
        return
    if height is not None:
        bump = _new(nodes, "ShaderNodeBump", ROLE_BOX_BUMP, info.bsdf, 220, 200)
        bump.inputs["Strength"].default_value = strength
        bump.inputs["Distance"].default_value = distance
        links.new(height, bump.inputs["Height"])
        info.box_nodes[ROLE_BOX_BUMP] = bump
        if normal_linked:
            tree.unlink_detail(info, normal, normal_socket)
            links.new(bump.outputs["Normal"], normal_socket)
        else:
            bump[KEY_LINK_TO] = tree.link_to_string(normal_socket)  # unlinked, and remembers where it goes
    elif normal_linked:
        tree.unlink_detail(info, normal, normal_socket)
        normal[KEY_PRE_BOX_NORMAL] = 1


# --- box -> UV ------------------------------------------------------------------------------------------------


def _output_from_string(node_tree, text):
    name, _, identifier = (text or "").partition("|")
    node = node_tree.nodes.get(name)
    return next((s for s in node.outputs if s.identifier == identifier), None) if node is not None else None


def restore_uv(info):
    """Put the tree back as it was in UV mode. Only for a tree analyse() reports as BOX or WORLD_BOX."""
    mapping = info.mapping
    node_tree = info.graph.node_tree
    nodes, links = node_tree.nodes, node_tree.links
    bump = info.box_nodes.get(ROLE_BOX_BUMP)
    bump_linked = bump is not None and info.normal_linked
    normal_socket = info.bsdf.inputs["Normal"] if info.bsdf is not None else None
    maps = [n for n in info.normal_maps if KEY_LINK_TO in n or KEY_PRE_BOX_NORMAL in n]

    # Normal map: relinked if the bump was in use (or, with no bump, if it was linked before box mode)
    relink = bump_linked if bump is not None else any(KEY_PRE_BOX_NORMAL in n for n in maps)
    if bump is not None:
        nodes.remove(bump)
        info.box_nodes.pop(ROLE_BOX_BUMP)
    for normal in maps:
        if relink:
            socket = tree.socket_from_string(node_tree, normal.get(KEY_LINK_TO))
            if socket is None or socket.is_linked:
                socket = normal_socket if normal_socket is not None and not normal_socket.is_linked else None
            if socket is not None:
                links.new(next(s for s in normal.outputs if s.enabled), socket)
                relink = False
                if KEY_LINK_TO in normal:
                    del normal[KEY_LINK_TO]
        if KEY_PRE_BOX_NORMAL in normal:
            del normal[KEY_PRE_BOX_NORMAL]

    # Mapping: its input, size and rotation
    source = _output_from_string(node_tree, mapping.get(KEY_UV_FROM))
    if source is None:  # the node it came from has been deleted: a fresh UV coordinate node
        coords = nodes.new("ShaderNodeTexCoord")
        x, y = getattr(mapping, "location_absolute", mapping.location)
        coords.location = (x - 400, y)
        source = coords.outputs["UV"]
    links.new(source, mapping.inputs["Vector"])
    for key, socket_name in ((KEY_PRE_BOX_SCALE, "Scale"), (KEY_PRE_BOX_ROTATION, "Rotation")):
        if key in mapping:
            mapping.inputs[socket_name].default_value = tuple(mapping[key])
            del mapping[key]
    if KEY_UV_FROM in mapping:
        del mapping[KEY_UV_FROM]
    _remove_roles(info, _CHAIN_ROLES)

    for image in info.images:
        image.projection = "FLAT"
        image.projection_blend = image.get(KEY_PRE_BOX_BLEND, 0.0)
        if KEY_PRE_BOX_BLEND in image:
            del image[KEY_PRE_BOX_BLEND]
    return True


# --- Controls -------------------------------------------------------------------------------------------------


def set_projection(info, projection):
    """Switch between UV, BOX and WORLD_BOX. True if the tree changed."""
    current = info.projection
    if projection not in PROJECTIONS or current is None or projection == current:
        return False
    if projection == UV:
        return restore_uv(info)
    if current == UV:
        _enter(info, projection)
    else:  # Object <-> World: only the coordinate source of the chain changes
        _remove_roles(info, (ROLE_BOX_COORDS, ROLE_BOX_TRANSFORM))
        _build_coords(info, projection)
    return True


def get_size(info):
    """The box size (width, metres): from the Mapping in box mode, the asset's real width otherwise."""
    if info.projection in BOX_PROJECTIONS:
        scale_x = info.mapping.inputs["Scale"].default_value[0]
        if abs(scale_x) > EPSILON:
            return 1.0 / scale_x
    return default_size(info.material)


def set_size(info, size):
    if info.projection not in BOX_PROJECTIONS:
        return False
    scale = info.mapping.inputs["Scale"]
    if abs(get_size(info) - size) <= EPSILON:
        return False
    scale.default_value = _scale_for(info.material, size)
    return True


def get_blend(info):
    return info.images[0].projection_blend if info.projection in BOX_PROJECTIONS and info.images else DEFAULT_BLEND


def set_blend(info, value):
    if info.projection not in BOX_PROJECTIONS or abs(get_blend(info) - value) <= EPSILON:
        return False
    for image in info.images:
        image.projection_blend = value
    return True
