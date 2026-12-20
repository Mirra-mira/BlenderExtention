"""Bake tóc và váy: ghi chuyển động thành keyframe thật trên xương.

Action gốc không bị sửa. Bake tạo một bản sao của action đang dùng rồi ghi keyframe vào bản
sao đó; "Dùng bake" chỉ đổi qua lại giữa hai action. Mỗi action gốc có một bản bake riêng.
"""
import json

import bpy
from bpy_extras.anim_utils import action_ensure_channelbag_for_slot

from . import common as C, hair, skirt
from .lang import T


def current_source(ob):
    """(action, tên slot) đang dùng trên armature. Chưa có animation thì là (None, "")."""
    ad = ob.animation_data
    if ad is None or ad.action is None:
        return None, ""
    return ad.action, ad.action_slot.identifier if ad.action_slot else ""


def find(ob):
    """Bản bake đã có của action đang dùng."""
    source, slot = current_source(ob)
    return next((b for b in ob.bone_helper.bakes
                 if b.action and b.source == source and b.slot == slot), None)


def use_action(context, ob, action, slot):
    """Đổi action rồi cập nhật tóc và váy theo action mới."""
    ad = ob.animation_data or ob.animation_data_create()
    ad.action = action
    if action is not None:
        ad.action_slot = action.slots.get(slot)
    hair.sync_bake(ob)
    context.scene.frame_set(context.scene.frame_current)
    hair.settle(context, ob)


def show(context, ob, bake):
    # Nhớ dáng hiện tại: khi tắt bake, xương không có key sẽ trở về đúng dáng này.
    ob.bone_helper.live_pose = json.dumps(
        {n: [v for row in ob.pose.bones[n].matrix_basis for v in row]
         for n in moving_bones(ob)})
    use_action(context, ob, bake.action, bake.action.slots[0].identifier
               if bake.slot == "" else bake.slot)


def rotation(matrix, mode, last):
    """(tên kênh xoay, giá trị) theo kiểu xoay của xương, nối liền với frame trước."""
    quat = matrix.to_quaternion()
    if mode == 'QUATERNION':
        if last is not None:
            quat.make_compatible(last)
        return "rotation_quaternion", quat
    if mode == 'AXIS_ANGLE':
        axis, angle = quat.to_axis_angle()
        return "rotation_axis_angle", (angle, *axis)
    return "rotation_euler", quat.to_euler(mode, last) if last else quat.to_euler(mode)


def moving_bones(ob):
    """{xương: True nếu cần key cả vị trí} của mọi lọn tóc và xương váy đang bật."""
    names = {l.pb.name: False for links in hair.get_chains(ob).values() if hair.is_on(links)
             for l in links}
    for pb, con in skirt.our_constraints(ob):
        if not con.mute:
            # Xương được hông mang theo di chuyển chứ không chỉ xoay.
            names[pb.name] = names.get(pb.name, False) or con.type == 'ARMATURE'
    return names


def record(context, ob, names):
    """Chạy từ Start đến End, đọc dáng nhìn thấy: {xương: {kênh: [giá trị từng frame]}}."""
    scene, wm = context.scene, context.window_manager
    before = scene.frame_current
    recorded = {n: {} for n in names}
    last = {}
    hair.forget(ob)         # lò xo bắt đầu từ dáng nghỉ, giống khi Play từ frame Start
    wm.progress_begin(scene.frame_start, scene.frame_end)
    try:
        for frame in range(scene.frame_start, scene.frame_end + 1):
            scene.frame_set(frame)
            context.view_layer.update()
            bones = ob.evaluated_get(context.evaluated_depsgraph_get()).pose.bones
            for n, moves in names.items():
                local = C.local_matrix(bones[n])
                channel, value = rotation(local, ob.pose.bones[n].rotation_mode, last.get(n))
                last[n] = value
                recorded[n].setdefault(channel, []).append(value)
                if moves:
                    recorded[n].setdefault("location", []).append(local.to_translation())
            wm.progress_update(frame)
    finally:
        wm.progress_end()
        scene.frame_set(before)
    return recorded


def write(ob, channelbag, start, recorded):
    """Ghi keyframe ở mọi frame, thay các key cũ cùng kênh của xương đó trong bản sao."""
    for name, channels in recorded.items():
        for channel, values in channels.items():
            path = ob.pose.bones[name].path_from_id(channel)
            for i in range(len(values[0])):
                old = channelbag.fcurves.find(path, index=i)
                if old is not None:
                    channelbag.fcurves.remove(old)
                curve = channelbag.fcurves.new(path, index=i, group_name=name)
                curve.keyframe_points.add(len(values))
                curve.keyframe_points.foreach_set(
                    "co", [x for k, v in enumerate(values) for x in (start + k, v[i])])
                for point in curve.keyframe_points:
                    point.interpolation = 'LINEAR'
                curve.update()


class BONEHELPER_OT_bake(hair.HairOperator, bpy.types.Operator):
    """Ghi chuyển động tóc và váy từ Start đến End thành keyframe trong một bản sao của action đang dùng. Action gốc giữ nguyên. Bake lại sẽ thay bản bake cũ"""
    bl_idname = "bone_helper.bake"
    bl_label = "Bake Hair and Skirt"

    def run(self, context, ob):
        hair.require_live(ob)
        names = moving_bones(ob)
        if not names:
            raise C.UserError(T("Không có tóc hay váy nào đang bật để bake"))
        scene = context.scene
        recorded = record(context, ob, names)

        source, slot_name = current_source(ob)
        bake = find(ob)
        name = f"{source.name if source else ob.name} Bake"
        if bake is None:
            bake = ob.bone_helper.bakes.add()
            bake.source, bake.slot = source, slot_name
        else:
            name = bake.action.name
            bpy.data.actions.remove(bake.action)
        action = source.copy() if source else bpy.data.actions.new(name)
        action.name = name
        slot = action.slots.get(slot_name) or action.slots.new('OBJECT', ob.name)
        write(ob, action_ensure_channelbag_for_slot(action, slot), scene.frame_start, recorded)
        bake.action = action
        show(context, ob, bake)
        self.report({'INFO'}, T("Đã bake {n} xương, frame {start} đến {end}", n=len(names),
                                start=scene.frame_start, end=scene.frame_end))


class BONEHELPER_OT_use_bake(hair.HairOperator, bpy.types.Operator):
    """Bật: tóc và váy chạy theo bản bake. Tắt: quay về action gốc, tóc và váy tính trực tiếp để chỉnh tiếp. Bản bake vẫn được giữ"""
    bl_idname = "bone_helper.use_bake"
    bl_label = "Use Bake"

    def run(self, context, ob):
        bake = hair.current_bake(ob)
        if bake is not None:
            use_action(context, ob, bake.source, bake.slot)
            return
        bake = find(ob)
        if bake is None:
            raise C.UserError(T("Action này chưa có bản bake. Hãy bấm Bake trước"))
        show(context, ob, bake)


classes = (BONEHELPER_OT_bake, BONEHELPER_OT_use_bake)
