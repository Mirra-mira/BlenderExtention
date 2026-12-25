"""Wind arrow, drawn over the viewport. It is not an object: nothing is added to the scene."""
import math

import bpy
import gpu
from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_location_3d
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import hair

SIDES = 16
MARGIN = 30     # khoảng cách tối thiểu tới mép khung nhìn, tính bằng pixel
_handle = None


def _ring(centre, u, v, radius):
    return [centre + radius * (math.cos(a) * u + math.sin(a) * v)
            for a in (math.tau * i / SIDES for i in range(SIDES))]


def _triangles(start, direction, length, colour, view):
    """Shaft and cone as shaded triangles, farthest first as seen through `view`."""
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
    # Mũi tên vẽ đè lên mọi thứ (không so độ sâu), nên phải tự vẽ mặt xa trước, mặt gần sau.
    faces.sort(key=lambda f: (view @ ((f[0] + f[1] + f[2]) / 3)).z)
    light = Vector((0.3, -0.5, 0.8)).normalized()
    pos, col = [], []
    for a, b, c in faces:
        shade = 0.7 + 0.3 * (b - a).cross(c - a).normalized().dot(light)
        pos += (a, b, c)
        col += [(*(x * shade for x in colour), 1.0)] * 3
    return pos, col


def _wind(ob):
    """(chiều gió, sức gió) đang chỉnh: gió chung, hoặc gió của preset đang chọn."""
    from . import presets       # presets imports this module
    return hair.wind_of(ob.bone_helper, presets.active(ob.bone_helper) or ob.bone_helper)


def _size(chains):
    """Chiều dài của chuỗi dài nhất."""
    return max(sum(l.pb.bone.length for l in links) for links in chains)


def placement(ob):
    """(start, direction, length) in world space, above the chains this wind blows on."""
    from . import presets
    bh = ob.bone_helper
    chains = list(hair.get_chains(ob).values())
    if not chains:
        return None
    direction, power = _wind(ob)
    mw = ob.matrix_world
    length = _size(chains) * mw.median_scale * (0.3 + 0.4 * min(power / (math.pi / 2), 1.0))
    # Đặt phía trên các xương mà cơn gió này thổi vào.
    chosen = presets.active(bh)
    users = [p for p in bh.presets if p == chosen or p.wind_shared and chosen.wind_shared]
    chains = [ls for ls in chains if hair.settings_of(bh, ls) in users] or chains
    roots = [mw @ links[0].pb.head for links in chains]
    centre = sum(roots, Vector()) / len(roots)
    # Tính từ gốc cao nhất: lấy trung bình thì các chuỗi váy kéo mũi tên xuống giữa đầu.
    centre.z = max(r.z for r in roots) + _size(chains) * mw.median_scale * 0.55
    return centre - direction * length / 2, direction, length


def _into_view(context, start, direction, length):
    """Dời mũi tên vừa đủ để nằm trọn trong khung nhìn, ví dụ khi đang zoom vào người."""
    region, view = context.region, context.region_data
    ends = [location_3d_to_region_2d(region, view, p)
            for p in (start, start + direction * length)]
    if None in ends:        # ở sau lưng camera
        return start, direction, length
    # Phần khung còn trống, trừ thanh công cụ và sidebar đang nằm đè lên.
    low, high = Vector((0, 0)), Vector((region.width, region.height))
    for r in context.area.regions:
        if r.width <= 1 or r.height <= 1:       # đang ẩn
            continue
        if r.alignment == 'RIGHT':
            high.x = min(high.x, r.x - region.x)
        elif r.alignment == 'LEFT':
            low.x = max(low.x, r.x + r.width - region.x)
        elif r.alignment == 'TOP':
            high.y = min(high.y, r.y - region.y)
        elif r.alignment == 'BOTTOM':
            low.y = max(low.y, r.y + r.height - region.y)
    move = Vector((0, 0))
    for i in (0, 1):
        a, b = sorted(e[i] for e in ends)
        move[i] = max(low[i] + MARGIN - a, 0.0) or min(high[i] - MARGIN - b, 0.0)
    if move.length > 0.0:
        start = region_2d_to_location_3d(region, view, ends[0] + move, start)
    return start, direction, length


def draw():
    context = bpy.context
    space = context.space_data
    if space is None or space.type != 'VIEW_3D' or not space.overlay.show_overlays:
        return
    for ob in context.visible_objects:
        if ob.type != 'ARMATURE' or not ob.bone_helper.has_hair:
            continue
        if not ob.bone_helper.wind_arrow:
            continue
        place = placement(ob)
        if place is None:
            continue
        # Grey while the wind strength is zero: direction only, nothing is blowing.
        colour = (0.1, 0.75, 1.0) if _wind(ob)[1] > 0.0 else (0.55, 0.55, 0.55)
        pos, col = _triangles(*_into_view(context, *place), colour, context.region_data.view_matrix)
        shader = gpu.shader.from_builtin('SMOOTH_COLOR')
        batch = batch_for_shader(shader, 'TRIS', {"pos": pos, "color": col})
        gpu.state.depth_test_set('NONE')        # luôn thấy được, kể cả khi nằm sau nhân vật
        batch.draw(shader)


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
