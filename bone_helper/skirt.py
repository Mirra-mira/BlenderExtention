"""Skirt: non-deforming MCH bones copy the thighs, skirt chains copy the MCH bones.

MCH Skirt Rotation.L/.R have the rest orientation of the thigh and hang under the hip,
so their local rotation is exactly "thigh relative to hip" whichever thigh bone is
picked, even when it lives in another armature. The topmost selected bone of each chain
then takes that local rotation, weighted by how close it sits to each leg.
"""
from collections import Counter

import bpy
from mathutils import Matrix, Quaternion

from . import common as C
from .lang import Described, T

MCH = "MCH Skirt Rotation"
ROLE = "bh_role"        # on our pose bones: "L", "R" or "Hip"


def mch_bones(ob):
    return {pb[ROLE]: pb for pb in ob.pose.bones if pb.get(C.MARK) == "skirt" and ROLE in pb}


def our_constraints(ob):
    return [(pb, con) for pb in ob.pose.bones if not C.is_ours(pb)
            for con in pb.constraints if con.name.startswith(C.SKIRT_CON)]


def motion(ob, pb):
    """Phần chuyển động mà constraint váy thêm vào xương `pb`: (xoay theo đùi, đi theo hông).

    Trả về None nếu xương không gắn váy. Tính lại đúng như Blender tính constraint, để phần
    tóc gắn trên cùng xương biết xương đang ở đâu trước khi tóc đung đưa.
    """
    cons = [c for c in pb.constraints if c.name.startswith(C.SKIRT_CON) and not c.mute]
    if not cons:
        return None
    turn, carry = Quaternion(), Matrix()
    for con in cons:
        if con.type == 'COPY_ROTATION':
            mch = ob.pose.bones[con.subtarget]
            # Đổi góc xoay của xương MCH sang hướng của xương váy (Local Space, Owner Orientation).
            diff = (mch.bone.matrix_local.inverted() @ pb.bone.matrix_local).to_quaternion()
            spin = diff.inverted() @ C.local_matrix(mch).to_quaternion() @ diff
            turn = Quaternion().slerp(spin, con.influence) @ turn
        else:
            mch = ob.pose.bones[con.targets[0].subtarget]
            carry = mch.matrix @ mch.bone.matrix_local.inverted()
    return turn, carry


def chain_roots(ob):
    return list(dict.fromkeys(pb.name for pb, con in our_constraints(ob)
                              if con.type == 'COPY_ROTATION'))


def is_on(ob):
    return any(not con.mute for _, con in our_constraints(ob) if con.type == 'COPY_ROTATION')


def find_roots(ob, forbidden):
    """Selection -> the topmost selected bone of every skirt chain."""
    selected = C.selected_bones(ob)
    if not selected:
        raise C.UserError(T("Chưa chọn xương váy nào. Hãy chọn các chuỗi xương váy"))
    tops = {pb.name: pb for pb in selected}
    roots = []

    def descend(pb):
        kids = C.real_children(pb)
        if len(kids) > 1:
            for k in kids:
                descend(k)
        elif kids or pb.bone.use_deform:    # skips a lone helper such as "Skirt_Root"
            if pb.name not in roots:
                roots.append(pb.name)

    for pb in tops.values():
        if any(a.name in tops for a in C.ancestors(pb)):
            continue
        for name in forbidden:
            b = ob.pose.bones[name]
            if pb == b or pb in C.ancestors(b):
                raise C.UserError(T(
                    "Xương '{bone}' là (hoặc chứa) xương đùi/hông '{name}'. "
                    "Chỉ chọn xương váy thôi", bone=pb.name, name=name))
        descend(pb)
    if not roots:
        raise C.UserError(T("Không tìm thấy chuỗi xương váy nào trong các xương đang chọn"))
    return roots


def apply_weights(ob):
    # Đang dùng bake thì keyframe đã có sẵn chuyển động của váy, constraint phải đứng yên.
    baked = ob.bone_helper.bake_shown
    for _, con in our_constraints(ob):
        if con.type == 'ARMATURE':
            con.influence = 0.0 if baked else 1.0
    mch = mch_bones(ob)
    if "L" not in mch or "R" not in mch:
        return
    s = ob.bone_helper
    left, right = mch["L"].bone, mch["R"].bone
    centre = (left.head_local + right.head_local) / 2
    lateral = left.head_local - right.head_local
    half = lateral.length / 2
    lateral.normalize()
    up = -((left.tail_local - left.head_local)
           + (right.tail_local - right.head_local)).normalized()
    front = lateral.cross(up).normalized()
    for pb, con in our_constraints(ob):
        if con.type != 'COPY_ROTATION':
            continue
        d = pb.bone.head_local - centre
        x, y = d.dot(lateral), d.dot(front)
        share = min(max(0.5 + x / (2 * half), 0.0), 1.0)    # 1 = left leg, 0 = right leg
        if con.name.endswith(" R"):
            share = 1.0 - share
        r = (x * x + y * y) ** 0.5
        behind = max(0.0, -y / r) if r > 1e-6 else 0.0
        con.influence = 0.0 if baked else \
            s.skirt_strength * share * (1.0 - behind * (1.0 - s.skirt_back))


def remove_selected(context, ob):
    """Release only the selected bones. Returns how many were released."""
    roots = chain_roots(ob)
    drop = {pb.name for pb in C.selected_bones(ob)} & set(roots)
    if not drop:
        raise C.UserError(T("Không có xương nào đang chọn được gắn theo đùi"))
    left = [n for n in roots if n not in drop]
    if not left:
        remove_all(context, ob)
        return len(drop)
    needed = {a.name for n in left for a in C.ancestors(ob.pose.bones[n])} | set(left)
    for pb, con in our_constraints(ob):
        if pb.name in drop and con.type == 'COPY_ROTATION' or \
                con.type == 'ARMATURE' and pb.name not in needed:
            pb.constraints.remove(con)
    return len(drop)


def remove_all(context, ob):
    for pb, con in our_constraints(ob):
        pb.constraints.remove(con)
    names = [pb.name for pb in ob.pose.bones if pb.get(C.MARK) == "skirt"]
    C.delete_bones(context, ob, names, C.COLL_SKIRT)


def build(context, ob, picks):
    rig = picks.rig
    if rig is None or rig.name not in context.view_layer.objects:
        raise C.UserError(T("Chưa chọn Armature chứa xương đùi (ô 'Rig')"))
    if not picks.thigh_l or not picks.thigh_r:
        raise C.UserError(T("Hãy pick đủ xương đùi trái và đùi phải"))
    for name in (picks.thigh_l, picks.thigh_r, picks.hip):
        if name and name not in rig.pose.bones:
            raise C.UserError(T("Không có xương '{name}' trong '{rig}'. Hãy pick lại đùi/hông",
                                name=name, rig=rig.name))
        if name and C.is_ours(rig.pose.bones[name]):
            raise C.UserError(T("'{name}' là xương của Physics Bone Helper, hãy pick xương đùi/hông thật",
                                name=name))
    if picks.thigh_l == picks.thigh_r:
        raise C.UserError(T("Đùi trái và đùi phải đang là cùng một xương"))
    rb = rig.data.bones
    if (rb[picks.thigh_l].head_local - rb[picks.thigh_r].head_local).length < 1e-4:
        raise C.UserError(T("Hai xương đùi nằm trùng vị trí, không phân được trái/phải"))

    same = rig == ob
    forbidden = [n for n in (picks.thigh_l, picks.thigh_r, picks.hip) if n] if same else []
    old = chain_roots(ob)
    roots = find_roots(ob, forbidden) if C.selected_bones(ob) or not old else []
    # One bone per chain: picking another bone of a chain moves the rotation there.
    new = set(roots)
    above = {a.name for n in roots for a in C.ancestors(ob.pose.bones[n])}
    old = [n for n in old if n not in above
           and not any(a.name in new for a in C.ancestors(ob.pose.bones[n]))]
    roots = list(dict.fromkeys(old + roots))

    # Who still needs to be carried by the hip: the parentless top of each chain, unless
    # the hip/thigh already hangs under that same top bone.
    carried = set()
    if same:
        for n in forbidden:
            carried.update(a.name for a in C.ancestors(ob.pose.bones[n]))
    tops = []
    for name in roots:
        line = [ob.pose.bones[name]] + C.ancestors(ob.pose.bones[name])
        if line[-1].name not in carried and line[-1].name not in tops:
            tops.append(line[-1].name)
    use_hip = bool(tops and picks.hip)
    parents = Counter(ob.data.bones[n].parent.name for n in roots if ob.data.bones[n].parent)
    parent = parents.most_common(1)[0][0] if parents else None

    remove_all(context, ob)

    sources = {"L": picks.thigh_l, "R": picks.thigh_r}
    if use_hip:
        sources["Hip"] = picks.hip
    to_local = ob.matrix_world.inverted_safe() @ rig.matrix_world
    rest = {}
    for role, name in sources.items():
        b = rb[name]
        m = to_local @ b.matrix_local
        rest[role] = (m.translation.copy(), m.to_quaternion().to_matrix(),
                      (to_local.to_3x3() @ (b.tail_local - b.head_local)).length)
    made = {}
    with C.edit_bones(context, ob) as ebs:
        for role in sorted(rest):       # Hip first
            head, rot, length = rest[role]
            eb = ebs.new(MCH + (" Hip" if role == "Hip" else "." + role))
            eb.head = head
            eb.tail = head + rot.col[1] * length
            eb.align_roll(rot.col[2])
            eb.use_deform = False
            eb.use_connect = False
            if role != "Hip":
                eb.parent = ebs[made["Hip"]] if use_hip else (ebs[parent] if parent else None)
            made[role] = eb.name
    C.mark_and_collect(ob, made.values(), "skirt", C.COLL_SKIRT)

    for role, name in made.items():
        pb = ob.pose.bones[name]
        pb[ROLE] = role
        for kind in ('COPY_LOCATION', 'COPY_ROTATION') if role == "Hip" else ('COPY_ROTATION',):
            con = pb.constraints.new(kind)
            con.name = C.SKIRT_CON
            con.target = rig
            con.subtarget = sources[role]
    for name in roots:
        for role in ("L", "R"):
            con = ob.pose.bones[name].constraints.new('COPY_ROTATION')
            con.name = f"{C.SKIRT_CON} {role}"
            con.target = ob
            con.subtarget = made[role]
            con.target_space = 'LOCAL_OWNER_ORIENT'
            con.owner_space = 'LOCAL'
            con.mix_mode = 'BEFORE'     # keeps the skirt's own posing on top
    if use_hip:
        for name in tops:
            con = ob.pose.bones[name].constraints.new('ARMATURE')
            con.name = f"{C.SKIRT_CON} Hip"
            t = con.targets.new()
            t.target = ob
            t.subtarget = made["Hip"]
    # Xương gắn cả tóc lẫn váy: váy xoay trước, tóc đung đưa sau cùng.
    for pb in ob.pose.bones:
        for i, con in enumerate(pb.constraints):
            if con.name.startswith(C.HAIR_CON):
                pb.constraints.move(i, len(pb.constraints) - 1)
                break
    apply_weights(ob)
    C.refresh(context, ob)
    return len(roots), bool(tops) and not use_hip


def run_safely(op, context, func):
    from . import colours, hair     # both import this module
    try:
        hair.require_live(C.require_pose_armature(context))
        func(context, C.require_pose_armature(context))
        colours.paint(context.active_object)
    except C.UserError as e:
        op.report({'ERROR'}, str(e))
        return {'CANCELLED'}
    if context.active_object.bone_helper.has_hair:
        hair.settle(context, context.active_object)     # váy vừa đổi thì tóc gắn trên nó đổi theo
    return {'FINISHED'}


def pose_poll(cls, context):
    ob = context.active_object
    if ob is None or ob.type != 'ARMATURE' or ob.mode != 'POSE':
        cls.poll_message_set(T("Cần chọn Armature và ở Pose Mode"))
        return False
    return True


class BONEHELPER_OT_skirt_pick(Described, bpy.types.Operator):
    """Lấy xương đang active làm xương này. Đùi bên kia và hông được điền giúp nếu còn trống"""
    bl_idname = "bone_helper.skirt_pick"
    bl_label = "Pick Active Bone"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    slot: bpy.props.EnumProperty(items=[('thigh_l', "Left Thigh", ""), ('thigh_r', "Right Thigh", ""),
                                        ('hip', "Hip", "")], options={'SKIP_SAVE'})
    poll = classmethod(pose_poll)

    def execute(self, context):
        def func(context, ob):
            bone = ob.data.bones.active
            if bone is None or C.is_ours(ob.pose.bones[bone.name]):
                raise C.UserError(T("Hãy bấm chọn một xương đùi/hông của rig trước"))
            picks = context.scene.bone_helper
            if picks.rig != ob:
                picks.rig = ob
                picks.thigh_l = picks.thigh_r = picks.hip = ""
            setattr(picks, self.slot, bone.name)
            if self.slot == 'hip':
                return
            other = 'thigh_r' if self.slot == 'thigh_l' else 'thigh_l'
            flipped = bpy.utils.flip_name(bone.name)
            if not getattr(picks, other) and flipped != bone.name and flipped in ob.data.bones:
                setattr(picks, other, flipped)
            a, b = (ob.pose.bones.get(n) for n in (picks.thigh_l, picks.thigh_r))
            if a and b and not picks.hip:
                shared = [x.name for x in C.ancestors(a) if x in C.ancestors(b)]
                picks.hip = shared[0] if shared else ""
        return run_safely(self, context, func)


class BONEHELPER_OT_skirt_add(Described, bpy.types.Operator):
    """Tạo xương MCH Skirt Rotation (Deform tắt) và gán đúng các xương váy đang chọn đi theo đùi"""
    bl_idname = "bone_helper.skirt_add"
    bl_label = "Create MCH Skirt Rotation"
    bl_options = {'REGISTER', 'UNDO'}
    poll = classmethod(pose_poll)

    def execute(self, context):
        def func(context, ob):
            C.require_editable(ob)
            count, no_hip = build(context, ob, context.scene.bone_helper)
            if no_hip:
                self.report({'WARNING'}, T(
                    "Đã gắn {n} chuỗi váy, nhưng váy chưa theo hông: "
                    "hãy pick thêm xương Hông rồi bấm lại", n=count))
            else:
                self.report({'INFO'}, T("Đã gắn {n} chuỗi váy theo đùi", n=count))
        return run_safely(self, context, func)


class BONEHELPER_OT_skirt_toggle(Described, bpy.types.Operator):
    """Bật/tắt việc váy xoay theo đùi (váy vẫn theo hông)"""
    bl_idname = "bone_helper.skirt_toggle"
    bl_label = "Toggle Skirt"
    bl_options = {'REGISTER', 'UNDO'}
    poll = classmethod(pose_poll)

    def execute(self, context):
        def func(context, ob):
            cons = [c for _, c in our_constraints(ob) if c.type == 'COPY_ROTATION']
            if not cons:
                raise C.UserError(T("Armature này chưa có váy nào do Physics Bone Helper tạo"))
            mute = is_on(ob)
            for con in cons:
                con.mute = mute
            C.refresh(context, ob)
        return run_safely(self, context, func)


class BONEHELPER_OT_skirt_remove(Described, bpy.types.Operator):
    """Gỡ phần Physics Bone Helper tạo cho váy"""
    bl_idname = "bone_helper.skirt_remove"
    bl_label = "Remove Skirt"
    bl_options = {'REGISTER', 'UNDO'}

    selected: bpy.props.BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})
    poll = classmethod(pose_poll)

    def execute(self, context):
        def func(context, ob):
            C.require_editable(ob)
            if not our_constraints(ob) and not mch_bones(ob):
                raise C.UserError(T("Armature này chưa có váy nào do Physics Bone Helper tạo"))
            if self.selected:
                count = remove_selected(context, ob)
                self.report({'INFO'}, T("Đã gỡ {n} xương khỏi phần váy", n=count))
            else:
                remove_all(context, ob)
                self.report({'INFO'}, T("Đã gỡ hết phần váy"))
            C.refresh(context, ob)
        return run_safely(self, context, func)


classes = (BONEHELPER_OT_skirt_pick, BONEHELPER_OT_skirt_add,
           BONEHELPER_OT_skirt_toggle, BONEHELPER_OT_skirt_remove)
