"""Nút thêm/xoá khối va chạm, danh sách trong panel và phần vẽ khối trên viewport."""
import math

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import arrow, collide, common as C, hair, skirt
from .lang import T

SIDES = 24
_handle = None


class BONEHELPER_OT_collider_add(hair.HairOperator, bpy.types.Operator):
    """Thêm khối va chạm cho các xương cơ thể đang chọn (đùi, hông, ngực, vai...)"""
    bl_idname = "bone_helper.collider_add"
    bl_label = "Add Colliders"

    shape: bpy.props.EnumProperty(name="Shape", items=collide.SHAPES)

    def run(self, context, ob):
        hair.require_live(ob)
        selected = C.selected_bones(ob)
        if not selected:
            raise C.UserError(T("Hãy chọn xương cơ thể trước: đùi, hông, ngực, vai..."))
        # Tóc và váy là thứ bị đẩy, không thể tự làm khối va chạm cho chính nó.
        moving = {l.pb.name for links in hair.get_chains(ob).values() for l in links}
        moving |= {pb.name for pb, _ in skirt.our_constraints(ob)}
        for pb in selected:
            if pb.name in moving:
                raise C.UserError(T("'{name}' là xương tóc hoặc váy. Chỉ chọn xương cơ thể thôi",
                                    name=pb.name))
        bh = ob.bone_helper
        new = [pb for pb in selected if pb.name not in bh.colliders]
        if not new:
            raise C.UserError(T("Các xương đang chọn đã có khối va chạm rồi"))
        for pb in new:
            item = bh.colliders.add()
            item.name = pb.name
            item.shape = self.shape
            # Chỉ là điểm bắt đầu, người dùng chỉnh tiếp. Quả cầu thì vừa ôm hết xương.
            item.radius = pb.bone.length * (0.5 if self.shape == 'SPHERE' else 0.25)
        bh.collider_index = len(bh.colliders) - 1
        self.report({'INFO'}, T("Đã thêm {n} khối. Chỉnh bán kính cho vừa cơ thể", n=len(new)))


class BONEHELPER_OT_collider_remove(hair.HairOperator, bpy.types.Operator):
    """Xoá khối va chạm đang chọn trong danh sách"""
    bl_idname = "bone_helper.collider_remove"
    bl_label = "Remove Collider"

    def run(self, context, ob):
        hair.require_live(ob)
        bh = ob.bone_helper
        if not 0 <= bh.collider_index < len(bh.colliders):
            raise C.UserError(T("Chưa chọn khối va chạm nào trong danh sách"))
        bh.colliders.remove(bh.collider_index)
        bh.collider_index = max(0, bh.collider_index - 1)
        if bh.has_hair:
            hair.settle(context, ob)


class BONEHELPER_MT_collider_add(bpy.types.Menu):
    bl_label = "Add Colliders"

    def draw(self, context):
        for key, name, _, icon, _ in collide.SHAPES:
            self.layout.operator("bone_helper.collider_add", text=T(name), icon=icon).shape = key


def draw_shape(layout, item):
    """Hai nút Capsule / Sphere để đổi kiểu của một khối đã thêm."""
    row = layout.row(align=True)
    for key, name, _, icon, _ in collide.SHAPES:
        row.prop_enum(item, "shape", key, text=T(name), icon=icon)


class BONEHELPER_UL_colliders(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_property, index):
        found = item.name in data.id_data.pose.bones
        row = layout.row(align=True)
        row.prop(item, "on", text="")
        # Xương bị đổi tên hoặc xoá thì khối không còn tác dụng: báo bằng icon lỗi.
        shape = next(icon for key, _, _, icon, _ in collide.SHAPES if key == item.shape)
        row.label(text=item.name, icon=shape if found else 'ERROR')


def skirt_without_hair(ob):
    """True nếu có dải váy chỉ xoay theo đùi, chưa gắn Damped Track nên không bị đẩy ra được."""
    moving = {l.pb.name for links in hair.get_chains(ob).values() for l in links}
    for name in moving.copy():
        moving.update(a.name for a in C.ancestors(ob.pose.bones[name]))
    return any(name not in moving for name in skirt.chain_roots(ob))


def outline(a, b, radius):
    """Các đoạn thẳng vẽ nên một viên nang: hai vòng tròn, bốn cạnh và hai chỏm cầu.

    Với quả cầu (a trùng b), hai chỏm ghép lại thành cầu."""
    axis = (b - a).normalized() if a != b else Vector((0.0, 0.0, 1.0))
    u = axis.orthogonal().normalized()
    v = axis.cross(u)
    lines = []
    for centre, out in ((a, -axis), (b, axis)):
        ring = [centre + radius * (math.cos(t) * u + math.sin(t) * v)
                for t in (math.tau * i / SIDES for i in range(SIDES + 1))]
        arcs = [[centre + radius * (math.cos(t) * side + math.sin(t) * out)
                 for t in (math.pi * i / (SIDES // 2) for i in range(SIDES // 2 + 1))]
                for side in (u, v)]
        for path in (ring, *arcs):
            for p, q in zip(path, path[1:]):
                lines += (p, q)
    for side in (u, v, -u, -v):
        lines += (a + side * radius, b + side * radius)
    return lines


def draw():
    context = bpy.context
    space = context.space_data
    if space is None or space.type != 'VIEW_3D' or not space.overlay.show_overlays:
        return
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    region = context.region
    for ob in context.visible_objects:
        if ob.type != 'ARMATURE' or ob.mode != 'POSE':
            continue
        bh = ob.bone_helper
        if not bh.collide_on or not bh.collide_show:
            continue
        mw = ob.matrix_world
        for i, item in enumerate(bh.colliders):
            pb = ob.pose.bones.get(item.name)
            if pb is None or not item.on or item.radius <= 0.0:
                continue
            # Màu trắng để không lẫn với màu xương. Khối đang chọn có nét đậm và rõ hơn.
            chosen = i == bh.collider_index
            lines = outline(*collide.ends(item, pb, mw), item.radius * mw.median_scale)
            batch = batch_for_shader(shader, 'LINES', {"pos": lines})
            gpu.state.blend_set('ALPHA')
            shader.uniform_float("viewportSize", (region.width, region.height))
            shader.uniform_float("lineWidth", 3.0 if chosen else 1.5)
            shader.uniform_float("color", (1.0, 1.0, 1.0, 1.0 if chosen else 0.45))
            batch.draw(shader)
            gpu.state.blend_set('NONE')


def register():
    global _handle
    _handle = bpy.types.SpaceView3D.draw_handler_add(draw, (), 'WINDOW', 'POST_VIEW')
    arrow.redraw()


def unregister():
    global _handle
    bpy.types.SpaceView3D.draw_handler_remove(_handle, 'WINDOW')
    _handle = None
    arrow.redraw()


classes = (BONEHELPER_OT_collider_add, BONEHELPER_OT_collider_remove, BONEHELPER_MT_collider_add,
           BONEHELPER_UL_colliders)
