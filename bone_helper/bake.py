"""Bake tóc và váy: ghi chuyển động thành keyframe thật trên xương.

Action gốc không bị sửa. Bake tạo một bản sao của action đang dùng rồi ghi keyframe vào bản
sao đó; "Dùng bake" chỉ đổi qua lại giữa hai action. Mỗi action gốc có thể có nhiều bản bake,
phân biệt bằng tên.
"""
import json
import math

import bpy
from bpy_extras.anim_utils import (action_ensure_channelbag_for_slot,
                                    action_get_channelbag_for_slot)

from . import common as C, hair, skirt
from .lang import T

MAX_LAPS = 8            # số vòng chạy lấy đà tối đa trước khi ghi


def current_source(ob):
    """(action, tên slot) đang dùng trên armature. Chưa có animation thì là (None, "")."""
    ad = ob.animation_data
    if ad is None or ad.action is None:
        return None, ""
    return ad.action, ad.action_slot.identifier if ad.action_slot else ""


def existing(ob):
    """Các bản bake của action gốc đang làm, kể cả khi đang xem một bản bake.

    Bản dùng gần nhất nằm cuối.
    """
    shown = hair.current_bake(ob)
    source, slot = (shown.source, shown.slot) if shown else current_source(ob)
    return [b for b in ob.bone_helper.bakes if b.action and b.source == source and b.slot == slot]


def target(ob):
    """(tên, bản bake sẽ bị thay) khi bấm Bake. Chưa có bản nào tên đó thì là (tên, None).

    Bake luôn dùng tên mặc định. Bản đã được đổi tên vì vậy không bao giờ bị ghi đè.
    """
    shown = hair.current_bake(ob)
    source = shown.source if shown else current_source(ob)[0]
    first = name = f"{source.name if source else ob.name} Bake"
    bakes = {b.action.name: b for b in existing(ob)}
    n = 2
    while True:
        if name in bakes:
            return name, bakes[name]
        if not any(a.name == name and not a.library for a in bpy.data.actions):
            return name, None
        name, n = f"{first} {n}", n + 1     # action khác đang giữ tên này


def require_bakeable(ob, everything):
    hair.require_live(ob)
    # Phần đang tắt mà đã có key cũ thì không cần ghi: nếu chỉ còn phần đó thì không có gì để bake.
    kept = set() if everything else {curve[0] for curve in kept_curves(ob)}
    if not moving_bones(ob, everything).keys() - kept:
        raise C.UserError(T("Không có tóc hay váy nào đang bật để bake"))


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
         for n in moving_bones(ob, everything=True)})     # phần đang tắt cũng có thể có key
    action, slot = bake.action, bake.slot or bake.action.slots[0].identifier
    # Đưa bản này xuống cuối danh sách để lần sau nút Dùng bake mở lại đúng nó.
    bakes = ob.bone_helper.bakes
    bakes.move([b.action for b in bakes].index(action), len(bakes) - 1)
    use_action(context, ob, action, slot)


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


def moving_bones(ob, everything=False):
    """{xương: True nếu cần key cả vị trí} của mọi lọn tóc và xương váy đang bật.

    `everything`: tính cả phần đang tắt.
    """
    names = {l.pb.name: False for links in hair.get_chains(ob).values()
             if everything or hair.is_on(links) for l in links}
    for pb, con in skirt.our_constraints(ob):
        if everything or not con.mute:
            # Xương được hông mang theo di chuyển chứ không chỉ xoay.
            names[pb.name] = names.get(pb.name, False) or con.type == 'ARMATURE'
    return names


def goto(context, ob, frame):
    """Sang frame này và trả về armature đã được tính xong."""
    context.scene.frame_set(frame)
    context.view_layer.update()
    context.window_manager.progress_update(frame)
    return ob.evaluated_get(context.evaluated_depsgraph_get())


def same_matrix(a, b, size):
    """(xoay giống nhau, vị trí giống nhau) giữa hai ma trận local."""
    turn = a.to_quaternion().rotation_difference(b.to_quaternion()).angle
    return min(turn, math.tau - turn) < 0.002, \
        (a.translation - b.translation).length < size * 1e-3


def pre_roll(context, ob, names, frames):
    """Chạy vài vòng không ghi, để khi ghi thì tóc đã có sẵn đà của cuối vòng trước.

    Dừng sớm khi hai vòng liên tiếp kết thúc giống nhau.
    """
    chains = {cid: ls for cid, ls in hair.get_chains(ob).items() if hair.is_on(ls)}
    if all(hair.settings_of(ob.bone_helper, ls).loop for ls in chains.values()):
        return          # chế độ Loop vốn đã khít, không có đà để chuẩn bị
    # Xương cơ thể gần nhất mà mỗi lọn gắn vào (bỏ qua các xương tự chuyển động).
    anchors = {cid: next((a.name for a in C.ancestors(ls[0].pb) if a.name not in names), None)
               for cid, ls in chains.items()}
    body = {a.name for n in names for a in C.ancestors(ob.pose.bones[n]) if a.name not in names}
    body |= {pb.name for pb in skirt.mch_bones(ob).values()}

    def place(ev, name):
        return ev.matrix_world @ ev.pose.bones[name].matrix if name else ev.matrix_world.copy()

    before = None
    for _ in range(MAX_LAPS):
        track = {name: [] for name in anchors.values()}
        poses = []
        for frame in frames:
            ev = goto(context, ob, frame)
            for name, places in track.items():
                places.append(place(ev, name))
            if frame in (frames[0], frames[-1]):
                poses.append({n: C.local_matrix(ev.pose.bones[n]) for n in body})

        # Nhân vật đi hẳn sang chỗ khác: quãng từ cuối về đầu dài hơn hẳn một bước bình thường.
        travels = False
        for places in track.values():
            spots = [m.translation for m in places]
            step = max(((b - a).length for a, b in zip(spots, spots[1:])), default=0.0)
            travels |= (spots[0] - spots[-1]).length > 3.0 * step + 1e-5
        # Frame cuối lặp lại đúng dáng frame đầu thì hai frame đó là cùng một thời điểm.
        # Ngược lại, frame đầu là bước kế tiếp của frame cuối.
        same = [same_matrix(poses[0][n], poses[-1][n], ob.data.bones[n].length) for n in body]
        repeats = all(turn and (spot or travels) for turn, spot in same)

        ends = {cid: [track[anchors[cid]][-1].inverted_safe() @ p for p in points]
                for cid, points in hair.positions(ob).items()}
        moves = {cid: track[name][0] @ track[name][-1].inverted_safe()
                 for cid, name in anchors.items()} if repeats or travels else {}
        hair.rewind(ob, frames[0] if repeats else frames[0] - 1, moves)
        hair.rolling = True
        if before is not None and all(
                (a - b).length < l.pb.bone.length * 0.002
                for cid, points in ends.items()
                for a, b, l in zip(points, before[cid], chains[cid])):
            break
        before = ends


def record(context, ob, names):
    """Chạy từ Start đến End, đọc dáng nhìn thấy: {xương: {kênh: [giá trị từng frame]}}."""
    scene, wm = context.scene, context.window_manager
    before = scene.frame_current
    frames = range(scene.frame_start, scene.frame_end + 1)
    recorded = {n: {} for n in names}
    last = {}
    hair.forget(ob)         # lò xo bắt đầu từ dáng nghỉ, giống khi Play từ frame Start
    wm.progress_begin(scene.frame_start, scene.frame_end)
    try:
        if ob.bone_helper.bake_cyclic:
            pre_roll(context, ob, names, frames)
        for frame in frames:
            bones = goto(context, ob, frame).pose.bones
            for n, moves in names.items():
                local = C.local_matrix(bones[n])
                channel, value = rotation(local, ob.pose.bones[n].rotation_mode, last.get(n))
                last[n] = value
                recorded[n].setdefault(channel, []).append(value)
                if moves:
                    recorded[n].setdefault("location", []).append(local.to_translation())
    finally:
        hair.rolling = False
        wm.progress_end()
        scene.frame_set(before)
    return recorded


def old_curves(ob, bake, names):
    """[(xương, đường dẫn, kênh, tọa độ key)] đã bake của các xương `names` trong bản `bake`."""
    slots = bake.action.slots
    bag = action_get_channelbag_for_slot(bake.action, slots.get(bake.slot) or slots[0])
    paths = {ob.pose.bones[n].path_from_id(channel): n for n in names
             for channel in ("rotation_quaternion", "rotation_euler", "rotation_axis_angle",
                             "location")}
    out = []
    for curve in bag.fcurves if bag else ():
        name, count = paths.get(curve.data_path), len(curve.keyframe_points)
        if name is None or count < 2:
            continue
        points = [0.0] * (count * 2)
        curve.keyframe_points.foreach_get("co", points)
        # Bake có key ở mọi frame. Key thưa là animation của action gốc, đã có sẵn trong bản sao.
        if round(points[-2] - points[0]) == count - 1:
            out.append((name, curve.data_path, curve.array_index, points))
    return out


def kept_curves(ob):
    """Key cũ của những phần đang tắt, lấy từ bản bake dùng gần nhất."""
    on = {l.pb.name for links in hair.get_chains(ob).values() if hair.is_on(links) for l in links}
    # Tắt váy chỉ tắt phần xoay theo đùi, xương trên cùng vẫn bám hông. Vẫn phải coi cả váy là
    # tắt: ghi mới riêng mấy xương đó thì chúng lệch với phần váy còn lại.
    if skirt.is_on(ob):
        on |= {pb.name for pb, con in skirt.our_constraints(ob) if not con.mute}
    bakes = existing(ob)
    off = moving_bones(ob, everything=True).keys() - on
    return old_curves(ob, bakes[-1], off) if bakes and off else []


def write_curve(channelbag, name, path, index, points):
    """Thay kênh này bằng các key `points` = [frame, giá trị, frame, giá trị...]."""
    old = channelbag.fcurves.find(path, index=index)
    if old is not None:
        channelbag.fcurves.remove(old)
    curve = channelbag.fcurves.new(path, index=index, group_name=name)
    curve.keyframe_points.add(len(points) // 2)
    curve.keyframe_points.foreach_set("co", points)
    for point in curve.keyframe_points:
        point.interpolation = 'LINEAR'
    curve.update()


def write(ob, channelbag, start, recorded):
    """Ghi keyframe ở mọi frame, thay các key cũ cùng kênh của xương đó trong bản sao."""
    for name, channels in recorded.items():
        for channel, values in channels.items():
            path = ob.pose.bones[name].path_from_id(channel)
            for i in range(len(values[0])):
                write_curve(channelbag, name, path, i,
                            [x for k, v in enumerate(values) for x in (start + k, v[i])])


class BONEHELPER_OT_bake(hair.HairOperator, bpy.types.Operator):
    """Ghi chuyển động của tóc và váy đang bật thành keyframe, từ Start đến End, trong một bản sao của action gốc. Phần đang tắt giữ keyframe của bản bake dùng gần nhất. Addon hỏi trước khi ghi đè"""
    bl_idname = "bone_helper.bake"
    bl_label = "Bake Hair and Skirt"

    everything: bpy.props.BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})     # nút Bake All

    @classmethod
    def description(cls, context, properties):
        if properties.everything:
            return T("Ghi lại toàn bộ tóc và váy, kể cả phần đang tắt, từ Start đến End trong một "
                     "bản sao của action gốc. Addon hỏi trước khi ghi đè")
        return T(cls.__doc__)

    def invoke(self, context, event):
        # Chỉ hỏi khi sắp thay một bản bake đã có. Bấm Cancel thì không có gì thay đổi.
        try:
            ob = C.require_pose_armature(context)
            require_bakeable(ob, self.everything)
            name, bake = target(ob)
        except C.UserError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        if bake is None:
            return self.execute(context)
        message = T("Bản '{name}' sẽ bị thay. Muốn giữ nó, hãy huỷ rồi đổi tên", name=name)
        if not self.everything and kept_curves(ob):
            message += "\n" + T("Phần đang tắt vẫn giữ keyframe cũ")
        return context.window_manager.invoke_confirm(
            self, event, title=T("Ghi đè bản bake?"), confirm_text=T("Ghi đè"), icon='WARNING',
            message=message)

    def run(self, context, ob):
        require_bakeable(ob, self.everything)
        name, bake = target(ob)
        names = moving_bones(ob, self.everything)
        scene = context.scene
        # Phải đọc trước khi bản bake cũ bị thay.
        kept = [] if self.everything else kept_curves(ob)
        # Bake All: bật tạm những phần đang tắt trong lúc ghi.
        muted = [l.con for links in hair.get_chains(ob).values() for l in links if l.con.mute]
        muted += [con for _, con in skirt.our_constraints(ob) if con.mute]
        try:
            for con in muted if self.everything else ():
                con.mute = False
            recorded = record(context, ob, names)
        finally:
            for con in muted:
                con.mute = True

        source, slot_name = current_source(ob)
        if bake is None:
            bake = ob.bone_helper.bakes.add()
            bake.source, bake.slot = source, slot_name
        else:
            bpy.data.actions.remove(bake.action)
        action = source.copy() if source else bpy.data.actions.new(name)
        action.name = name
        slot = action.slots.get(slot_name) or action.slots.new('OBJECT', ob.name)
        channelbag = action_ensure_channelbag_for_slot(action, slot)
        write(ob, channelbag, scene.frame_start, recorded)
        for curve in kept:
            write_curve(channelbag, *curve)
        bake.action = action
        show(context, ob, bake)
        text = "Đã bake {n} xương, frame {start} đến {end}"
        if kept:
            text = ("Đã bake {n} xương, frame {start} đến {end}. "
                    "Giữ {kept} xương đang tắt từ bản bake trước")
        old = {curve[0] for curve in kept}
        self.report({'INFO'}, T(text, n=len(names.keys() - old), start=scene.frame_start,
                                end=scene.frame_end, kept=len(old)))


class BONEHELPER_OT_use_bake(hair.HairOperator, bpy.types.Operator):
    """Bật: tóc và váy chạy theo bản bake. Tắt: quay về action gốc, tóc và váy tính trực tiếp để chỉnh tiếp. Bản bake vẫn được giữ"""
    bl_idname = "bone_helper.use_bake"
    bl_label = "Use Bake"

    name: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})     # trống: bật/tắt

    def run(self, context, ob):
        bake = hair.current_bake(ob)
        if bake is not None:
            # Luôn về action gốc trước, để dáng xương được nhớ không phải là dáng của bản bake.
            use_action(context, ob, bake.source, bake.slot)
            if not self.name:
                return
        bakes = [b for b in existing(ob) if self.name in ("", b.action.name)]
        bake = bakes[-1] if bakes else None
        if bake is None:
            raise C.UserError(T("Action này chưa có bản bake. Hãy bấm Bake trước"))
        show(context, ob, bake)


class BONEHELPER_MT_bakes(bpy.types.Menu):
    bl_label = "Bakes"

    def draw(self, context):
        ob = context.active_object
        current = hair.current_bake(ob)
        for bake in sorted(existing(ob), key=lambda b: b.action.name):
            self.layout.operator("bone_helper.use_bake", text=bake.action.name, translate=False,
                                 icon='CHECKMARK' if bake == current else 'ACTION'
                                 ).name = bake.action.name


classes = (BONEHELPER_OT_bake, BONEHELPER_OT_use_bake, BONEHELPER_MT_bakes)
