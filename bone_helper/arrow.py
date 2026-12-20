"""Wind arrow, drawn over the viewport. It is not an object: nothing is added to the scene."""
import math

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import hair

SIDES = 16
_handle = None


def _ring(centre, u, v, radius):
    return [centre + radius * (math.cos(a) * u + math.sin(a) * v)
            for a in (math.tau * i / SIDES for i in range(SIDES))]


def _triangles(start, direction, length, colour):
    """Shaft and cone as shaded triangles."""
    u = direction.orthogonal().normalized()
    v = direction.cross(u)
    neck = start + direction * length * 0.7
    tip = start + direction * length
    thin, wide = length * 0.045, length * 0.13
    back, front = _ring(start, u, v, thin), _ring(neck, u, v, thin)
    base = _ring(neck, u, v, wide)
    faces = []
    for i in range(SIDES):
        j = (i + 1) % SIDES
        faces += [(start, back[j], back[i]), (back[i], back[j], front[j]),
                  (back[i], front[j], front[i]), (neck, base[j], base[i]),
                  (base[i], base[j], tip)]
    light = Vector((0.3, -0.5, 0.8)).normalized()
    pos, col = [], []
    for a, b, c in faces:
        shade = 0.7 + 0.3 * (b - a).cross(c - a).normalized().dot(light)
        pos += (a, b, c)
        col += [(*(x * shade for x in colour), 1.0)] * 3
    return pos, col


def _strength(ob):
    """Wind strength of the preset being edited; all presets share the wind direction."""
    from . import presets       # presets imports this module
    return (presets.active(ob.bone_helper) or ob.bone_helper).wind_angle


def placement(ob):
    """(start, direction, length) in world space, above the roots of the hair chains."""
    chains = list(hair.get_chains(ob).values())
    if not chains:
        return None
    mw = ob.matrix_world
    roots = [mw @ links[0].pb.head for links in chains]
    size = max(sum(l.pb.bone.length for l in links) for links in chains) * mw.median_scale
    length = size * (0.3 + 0.4 * min(_strength(ob) / (math.pi / 2), 1.0))
    direction = hair.wind_vector(ob.bone_helper)
    centre = sum(roots, Vector()) / len(roots) + Vector((0.0, 0.0, size * 0.55))
    return centre - direction * length / 2, direction, length


def draw():
    context = bpy.context
    space = context.space_data
    if space is None or space.type != 'VIEW_3D' or not space.overlay.show_overlays:
        return
    for ob in context.visible_objects:
        if ob.type != 'ARMATURE' or not ob.bone_helper.has_hair:
            continue
        # Tắt gió thì ẩn luôn mũi tên.
        if not ob.bone_helper.wind_on or not ob.bone_helper.wind_arrow:
            continue
        place = placement(ob)
        if place is None:
            continue
        # Grey while the wind strength is zero: direction only, nothing is blowing.
        colour = (0.1, 0.75, 1.0) if _strength(ob) > 0.0 else (0.55, 0.55, 0.55)
        pos, col = _triangles(*place, colour)
        shader = gpu.shader.from_builtin('SMOOTH_COLOR')
        batch = batch_for_shader(shader, 'TRIS', {"pos": pos, "color": col})
        gpu.state.depth_test_set('LESS_EQUAL')
        gpu.state.depth_mask_set(True)
        batch.draw(shader)
        gpu.state.depth_mask_set(False)
        gpu.state.depth_test_set('NONE')


def redraw(self=None, context=None):
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def register():
    global _handle
    _handle = bpy.types.SpaceView3D.draw_handler_add(draw, (), 'WINDOW', 'POST_VIEW')
    redraw()


def unregister():
    global _handle
    bpy.types.SpaceView3D.draw_handler_remove(_handle, 'WINDOW')
    _handle = None
    redraw()
