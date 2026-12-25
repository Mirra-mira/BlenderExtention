"""Hair: one Damped Track per bone, aimed at a hidden MCH target near the bone's tail.

Damped Track has no memory, so it cannot lag by itself. The lag comes from a small
spring solver that moves the targets on every frame change. Targets are children of
the chain's parent (e.g. the head), never of the chain, so there is no dependency loop.

Wind bends the pose the hair returns to, so it applies with or without Loop.

In Loop mode the targets follow a travelling sine wave instead of the springs. It depends
on the frame number only, so it repeats exactly and any frame can be jumped to.
"""
import json
import math
import uuid
import zlib

import bpy
from bpy.app.handlers import persistent
from mathutils import Matrix, Quaternion, Vector

from . import collide, common as C, skirt
from .lang import Described, T, tip

PRESET = "bh_preset"    # on target pose bones: uid of the preset the chain uses
CHAIN = "bh_chain"      # on target pose bones: id of the chain
BASIS = "bh_basis"      # on target pose bones: matrix_basis of the hair bone when attached

rolling = False         # True khi bake chạy nối vòng: qua frame Start vẫn giữ đà
_state = {}             # (object uid, chain id) -> {"frame", "cur", "prev"}


class Link:
    __slots__ = ("pb", "con", "target")

    def __init__(self, pb, con, target):
        self.pb, self.con, self.target = pb, con, target


def get_chains(ob):
    """{chain id: [Link, ...]} ordered root to tip, parents before children."""
    chains = {}
    for pb in ob.pose.bones:
        for con in pb.constraints:
            if con.type == 'DAMPED_TRACK' and con.name.startswith(C.HAIR_CON):
                target = ob.pose.bones.get(con.subtarget)
                if target is not None and CHAIN in target:
                    chains.setdefault(target[CHAIN], []).append(Link(pb, con, target))
                break
    for links in chains.values():
        links.sort(key=lambda l: len(C.ancestors(l.pb)))
    return dict(sorted(chains.items(), key=lambda kv: len(C.ancestors(kv[1][0].pb))))


def is_on(links):
    return any(not l.con.mute for l in links)


def build_selection(ob, follow):
    """Turn the selection into chains of at least one bone, splitting at branches."""
    selected = {pb.name for pb in C.selected_bones(ob)}
    if not selected:
        raise C.UserError(T("Chưa chọn xương nào. Hãy chọn xương gốc của từng chuỗi"))
    chains = []

    def walk(pb):
        chain = [pb]
        while True:
            kids = C.real_children(chain[-1])
            picked = [k for k in kids if k.name in selected]
            if len(picked) == 1:
                chain.append(picked[0])
            elif picked:
                chains.append(chain)
                for k in picked:
                    walk(k)
                return
            elif follow and len(kids) == 1:
                chain.append(kids[0])
            else:
                if follow and len(kids) > 1 and chain[-1].name in selected:
                    raise C.UserError(T(
                        "Xương '{bone}' có {n} nhánh con. "
                        "Hãy chọn xương gốc của từng chuỗi thay vì xương này",
                        bone=chain[-1].name, n=len(kids)))
                break
        chains.append(chain)

    for pb in ob.pose.bones:
        if pb.name in selected and not any(a.name in selected for a in C.ancestors(pb)):
            walk(pb)
    return _dedupe(chains)


def _dedupe(chains):
    # With gaps in the selection two walks can reach the same bone: keep the first.
    seen, out = set(), []
    for chain in chains:
        keep = []
        for pb in chain:
            if pb.name in seen:
                break
            seen.add(pb.name)
            keep.append(pb)
        if keep:
            out.append(keep)
    return out


def settings_of(bh, links):
    """Preset of a chain. Files from before presets keep their settings on `bh` itself."""
    uid = links[0].target.get(PRESET)
    for preset in bh.presets:
        if preset.uid == uid:
            return preset
    return bh.presets[0] if bh.presets else bh


def current_bake(ob):
    """Bản bake đang chạy trên armature, hoặc None khi tóc và váy được tính trực tiếp."""
    action = ob.animation_data.action if ob.animation_data else None
    if action is None:
        return None
    return next((b for b in ob.bone_helper.bakes if b.action == action), None)


def require_live(ob):
    if current_bake(ob) is not None:
        raise C.UserError(T("Đang dùng bản bake. Hãy tắt Dùng bake trước"))


def sync_bake(ob):
    """Cho constraint khớp với action đang dùng, kể cả khi đổi action bằng Action Editor.

    Trả về True nếu vừa có thay đổi.
    """
    bh = ob.bone_helper
    baked = current_bake(ob) is not None
    if baked == bh.bake_shown:
        return False
    bh.bake_shown = baked
    if not baked:
        # Keyframe bake để lại dáng cuối cùng trên xương: trả về dáng trước khi bật bake.
        for name, v in json.loads(bh.live_pose or "{}").items():
            if name in ob.pose.bones:
                ob.pose.bones[name].matrix_basis = Matrix([v[i:i + 4] for i in range(0, 16, 4)])
    apply_influence(ob)
    skirt.apply_weights(ob)
    return True


def apply_influence(ob):
    baked = ob.bone_helper.bake_shown
    for links in get_chains(ob).values():
        s = settings_of(ob.bone_helper, links)
        n = len(links)
        for i, l in enumerate(links):
            t = i / (n - 1) if n > 1 else 1.0
            # Đang dùng bake thì keyframe đã có sẵn độ lệch, constraint phải đứng yên.
            l.con.influence = 0.0 if baked else \
                s.hair_strength * (s.hair_root + (1.0 - s.hair_root) * t)


def loop_time(scene):
    """Position in the loop, 0..1. The frame after the last one equals the first one."""
    length = scene.frame_end - scene.frame_start + 1
    return (scene.frame_current_final - scene.frame_start) / length


def wind_vector(s):
    """World direction the wind blows towards."""
    return Vector((math.cos(s.wind_lift) * math.cos(s.wind_direction),
                   math.cos(s.wind_lift) * math.sin(s.wind_direction),
                   math.sin(s.wind_lift)))


def wind_of(bh, s):
    """(chiều gió, sức gió) thổi vào các chuỗi dùng preset `s`."""
    if s.wind_shared:       # preset này bật Gió chung
        return wind_vector(bh), bh.wind_strength
    return wind_vector(s), s.wind_angle


def solve(ob, depsgraph, only=None, frame=None, steps=0, wave=None, plain=False):
    """Move the targets. steps == 0 puts them on the un-simulated pose (no swing)
    and steps == None leaves spring chains where they are.

    `wave` is a loop_time(), used by the chains whose preset is in Loop mode.
    `plain` ignores wind and colliders, giving the exact pose without Physics Bone Helper.

    Trả về False nếu mọi chuỗi đều đang tắt, tức là không có gì để tính.
    """
    ev = ob.evaluated_get(depsgraph)
    bh = ev.bone_helper     # evaluated, so keyed settings also work while rendering
    mw = ev.matrix_world.copy()
    mwi = mw.inverted_safe()
    uid = ob.session_uid
    time = wave
    solved = {}
    chains = get_chains(ob)
    # Khối va chạm theo dáng cơ thể ở frame này. Xương tóc không thể tự làm khối cho mình.
    shapes = [] if plain else collide.capsules(
        ev, skip={l.pb.name for links in chains.values() for l in links})

    for cid, links in chains.items():
        if (only is not None and cid not in only) or not is_on(links):
            continue
        s = settings_of(bh, links)
        wave = time if s.loop and not plain else None
        if wave is None and steps is None:
            continue
        keep = 1.0 - s.hair_damping
        parent = links[0].pb.parent
        pmat = None
        if parent is not None:
            pmat = solved.get(parent.name) or ev.pose.bones[parent.name].matrix.copy()

        st = _state.get((uid, cid))
        fresh = wave is not None or steps == 0 or st is None or len(st["cur"]) != len(links)
        if fresh:
            st = {"cur": [None] * len(links), "prev": [None] * len(links)}
            _state[(uid, cid)] = st
        st["frame"] = frame
        cur, prev = st["cur"], st["prev"]
        n = len(links)
        # Bends add up along a chain, so long chains need stiffer joints to feel the same.
        stiff = min((0.005 + 0.5 * s.hair_stiffness ** 2) * max(1.0, n / 5), 0.6)
        # Read the evaluated pose: while rendering, keyed values never reach the original.
        basis = [ev.pose.bones[l.pb.name].matrix_basis.copy() for l in links]

        # Xương gắn cả váy: cộng phần xoay theo đùi vào dáng gốc, rồi tóc mới đung đưa quanh đó.
        carry = [None] * n
        for i, l in enumerate(links):
            move = skirt.motion(ev, ev.pose.bones[l.pb.name])
            if move is not None:
                turn, carry[i] = move
                loc = Matrix.Translation(basis[i].translation)
                basis[i] = loc @ turn.to_matrix().to_4x4() @ loc.inverted() @ basis[i]

        # Angles are given for the tip; share them between the bones of the chain.
        infl_sum = sum(l.con.influence for l in links if not l.con.mute)
        share = s.hair_strength / infl_sum if infl_sum > 1e-6 else 0.0
        wind, power = wind_of(bh, s)
        lean = wind * math.tan(0.0 if plain else min(power * share, 1.4))
        if wave is not None:
            angle = s.loop_angle * share
            # Stable per chain, so locks differ but every playback is the same.
            shift = zlib.crc32(links[0].pb.name.encode()) / 2 ** 32 * s.loop_variation

        for _ in range(1 if fresh else steps):
            mat = pmat
            for i, l in enumerate(links):
                bone = l.pb.bone
                if bone.parent is not None:
                    m = bone.convert_local_to_pose(
                        basis[i], bone.matrix_local, parent_matrix=mat,
                        parent_matrix_local=bone.parent.matrix_local)
                else:
                    m = bone.convert_local_to_pose(basis[i], bone.matrix_local)
                if carry[i] is not None:
                    m = carry[i] @ m
                head = m.translation.copy()
                axis = m.col[1].to_3d() * bone.length
                goal = mw @ (head + axis)
                head_w = mw @ head
                length = (goal - head_w).length
                goal = head_w + (goal - head_w + lean * length).normalized() * length
                if wave is not None:
                    lag = s.loop_delay * i / max(n - 1, 1)
                    beat = math.tau * (s.loop_cycles * wave - lag - shift)
                    # Y lệch X một phần tư nhịp (cos thay cho sin): ngọn đi vòng bầu dục,
                    # thay vì qua lại trên một đường chéo.
                    turns = angle * s.loop_x * math.sin(beat), angle * s.loop_y * math.cos(beat)
                    push = length * Vector((*(math.tan(max(-1.4, min(1.4, t))) for t in turns),
                                            0.0))
                    cur[i] = head_w + (goal - head_w + push).normalized() * length
                    prev[i] = cur[i].copy()
                elif fresh:
                    cur[i], prev[i] = goal.copy(), goal.copy()
                else:
                    k = stiff * (1.4 - 0.8 * i / max(n - 1, 1))
                    p = cur[i] + (cur[i] - prev[i]) * keep + (goal - cur[i]) * k
                    p.z -= s.hair_gravity * length * 0.02
                    d = p - head_w
                    if d.length < 1e-9:
                        d = goal - head_w
                    prev[i] = cur[i]
                    cur[i] = head_w + d.normalized() * length
                # Same swing Damped Track will produce, so the next joint is exact.
                infl = 0.0 if l.con.mute else l.con.influence
                q = axis.rotation_difference(mwi @ cur[i] - head)
                swing = Quaternion().slerp(q, infl)
                if shapes and infl > 0.01:
                    # Xét vị trí thật của xương (sau khi nhân độ ảnh hưởng), không phải của đích.
                    tip_w = collide.push(shapes, head_w, mw @ (head + swing @ axis))
                    if tip_w is not None:
                        # Constraint chỉ xoay một phần `infl`, nên đích phải đặt xa hơn cho đủ.
                        around, angle_out = axis.rotation_difference(
                            mwi @ tip_w - head).to_axis_angle()
                        q = Quaternion(around, min(angle_out / infl, math.radians(170)))
                        swing = Quaternion().slerp(q, infl)
                        out = mw @ (head + q @ axis)
                        # Dời cả vị trí cũ, để cú đẩy không biến thành đà làm tóc nảy ra xa.
                        prev[i] = prev[i] + (out - cur[i])
                        cur[i] = out
                rot = swing.to_matrix().to_4x4()
                m = Matrix.Translation(head) @ rot @ Matrix.Translation(-head) @ m
                mat = m
                solved[l.pb.name] = m

        for i, l in enumerate(links):
            tb = l.target.bone
            if pmat is not None:
                rest = pmat @ parent.bone.matrix_local.inverted_safe() @ tb.matrix_local
            else:
                rest = tb.matrix_local
            l.target.location = rest.inverted_safe() @ (mwi @ cur[i])
    return any(is_on(links) for links in chains.values())


@persistent
def on_frame(scene, depsgraph=None):
    if depsgraph is None:
        depsgraph = bpy.context.evaluated_depsgraph_get()
    frame = scene.frame_current
    fps = scene.render.fps / scene.render.fps_base
    sub = max(1, round(60.0 / fps))
    for ob in scene.objects:
        if ob.type != 'ARMATURE' or ob.mode == 'EDIT':
            continue
        # Rig chỉ có váy vẫn cần theo dõi việc đổi sang/khỏi bản bake.
        if not ob.bone_helper.has_hair and not ob.bone_helper.bakes:
            continue
        if sync_bake(ob):
            # Dáng xương vừa đổi: tính lại ngay để frame này không dùng dáng cũ.
            ob.update_tag(refresh={'OBJECT', 'DATA', 'TIME'})
            depsgraph.update()
        if ob.bone_helper.bake_shown or not ob.bone_helper.has_hair:
            continue
        last = {st.get("frame") for (uid, _), st in _state.items() if uid == ob.session_uid}
        last = last.pop() if len(last) == 1 else None
        delta = frame - last if last is not None else None
        # Small forward steps are playback (maybe with dropped frames). Anything else is
        # a jump, where there is no motion to inherit: start from the plain pose.
        playing = delta is not None and 0 < delta <= 5 and (
            frame != scene.frame_start or rolling)
        steps = None if delta == 0 else sub * delta if playing else 0
        if not solve(ob, depsgraph, frame=frame, steps=steps, wave=loop_time(scene)):
            continue        # vật lý đang tắt hết: đừng bắt Blender tính lại cả rig và mesh
        # A render re-evaluates from the original pose, which holds no keyed values: without
        # re-running the animation the head would snap back while the hair keeps swinging.
        ob.update_tag(refresh={'OBJECT', 'DATA', 'TIME'})


@persistent
def on_load(*_):
    _state.clear()


def forget(ob):
    """Clear simulation memory."""
    for key in [k for k in _state if k[0] == ob.session_uid]:
        del _state[key]


def rewind(ob, frame, moves):
    """Đưa bộ nhớ lò xo về đầu clip mà vẫn giữ đà, để vòng sau chạy tiếp vòng trước.

    `moves` là {chain id: ma trận World} dời tóc theo chỗ đứng của nhân vật ở đầu clip.
    """
    for (uid, cid), st in _state.items():
        if uid == ob.session_uid:
            st["frame"] = frame
            if cid in moves:
                for key in ("cur", "prev"):
                    st[key] = [moves[cid] @ p for p in st[key]]


def positions(ob):
    """{chain id: [vị trí World của từng đích]} đang nhớ."""
    return {cid: list(st["cur"]) for (uid, cid), st in _state.items() if uid == ob.session_uid}


def settle(context, ob, only=None, plain=False):
    """Clear simulation memory; targets at rest in the wind, or on the wave in Loop mode.

    `plain` puts them on the exact pose without wind or wave.
    """
    forget(ob)
    C.refresh(context, ob)
    solve(ob, context.evaluated_depsgraph_get(), only=only, frame=context.scene.frame_current,
          wave=loop_time(context.scene), plain=plain)
    C.refresh(context, ob)


def pick_chains(ob, chain_id):
    """One chain by id, else the chains touched by the selection, else all of them."""
    require_live(ob)
    chains = get_chains(ob)
    if not chains:
        raise C.UserError(T("Armature này chưa có chuỗi tóc nào do Physics Bone Helper tạo"))
    if chain_id:
        if chain_id not in chains:
            raise C.UserError(T("Không tìm thấy chuỗi tóc này"))
        return {chain_id: chains[chain_id]}
    hit = {cid: ls for cid, ls in chains.items() if is_selected(ls)}
    return hit or chains


class HairOperator(Described):
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if ob is None or ob.type != 'ARMATURE' or ob.mode != 'POSE':
            cls.poll_message_set(T("Cần chọn Armature và ở Pose Mode"))
            return False
        return True

    def execute(self, context):
        from . import colours       # colours imports this module
        try:
            self.run(context, C.require_pose_armature(context))
            colours.paint(context.active_object)
        except C.UserError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        return {'FINISHED'}


def attach(context, ob, follow):
    """Thêm vật lý cho các xương đang chọn, dùng preset đang chọn trong danh sách.

    Trả về (số chuỗi đã gắn, số xương đã gắn, số chuỗi bỏ qua vì đã gắn từ trước).
    """
    from . import presets       # presets imports this module
    C.require_editable(ob)
    require_live(ob)
    attached = {l.pb.name for ls in get_chains(ob).values() for l in ls}
    chains = build_selection(ob, follow)
    new = [ch for ch in chains if not any(pb.name in attached for pb in ch)]
    if not new:
        raise C.UserError(T("Các xương đang chọn đã được gắn rồi. Dùng Reset hoặc Gỡ bỏ"))

    # Names only: pose bone pointers do not survive Edit Mode.
    names = [[pb.name for pb in ch] for ch in new]
    parents = [ch[0].parent.name if ch[0].parent else None for ch in new]
    made = {}
    # Lấy trước khi vào Edit Mode, vì đổi xương active có thể làm danh sách nhảy sang preset khác.
    uid = presets.ensure(ob).uid
    with C.edit_bones(context, ob) as ebs:
        for chain, parent in zip(names, parents):
            for name in chain:
                src = ebs[name]
                eb = ebs.new("MCH Hair " + name)
                eb.head = src.tail
                eb.tail = src.tail + src.vector * 0.25
                eb.roll = src.roll
                eb.use_deform = False
                eb.use_connect = False
                eb.parent = ebs[parent] if parent else None
                made[name] = eb.name
    C.mark_and_collect(ob, made.values(), "hair", C.COLL_HAIR)

    for chain in names:
        cid = uuid.uuid4().hex[:12]
        for name in chain:
            pb, target = ob.pose.bones[name], ob.pose.bones[made[name]]
            target[CHAIN] = cid
            target[PRESET] = uid
            target[BASIS] = [v for row in pb.matrix_basis for v in row]
            con = pb.constraints.new('DAMPED_TRACK')
            con.name = C.HAIR_CON
            con.target = ob
            con.subtarget = target.name
            con.track_axis = 'TRACK_Y'
    ob.bone_helper.has_hair = True
    ob.bone_helper.wind_split = True
    apply_influence(ob)
    settle(context, ob)
    return len(new), len(made), len(chains) - len(new)


class BONEHELPER_OT_hair_add(HairOperator, bpy.types.Operator):
    """Gắn Damped Track cho các chuỗi xương tóc đang chọn"""
    bl_idname = "bone_helper.hair_add"
    bl_label = "Add Physic"

    follow: bpy.props.BoolProperty(
        name="Tự lấy cả chuỗi con", default=True,
        description=tip("Chỉ cần chọn xương gốc, các xương con nối tiếp được thêm tự động"))

    def draw(self, context):
        self.layout.prop(self, "follow", text=T("Tự lấy cả chuỗi con"))

    def run(self, context, ob):
        done, bones, skipped = attach(context, ob, self.follow)
        count = {"chains": done, "bones": bones}
        if skipped:
            self.report({'INFO'}, T("Đã gắn {chains} chuỗi, {bones} xương "
                                    "(bỏ qua {skipped} chuỗi đã gắn)", skipped=skipped, **count))
        else:
            self.report({'INFO'}, T("Đã gắn {chains} chuỗi, {bones} xương", **count))


def is_selected(links):
    return any(l.pb.select for l in links)


class BONEHELPER_OT_hair_select(HairOperator, bpy.types.Operator):
    """Chọn các xương của chuỗi này"""
    bl_idname = "bone_helper.hair_select"
    bl_label = "Select Hair Strand"

    chain: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def run(self, context, ob):
        links = get_chains(ob).get(self.chain)
        if links is None:
            raise C.UserError(T("Không tìm thấy chuỗi tóc này"))
        for pb in ob.pose.bones:
            pb.select = False
        for l in links:
            l.pb.select = True
        ob.data.bones.active = links[0].pb.bone


class BONEHELPER_OT_hair_toggle(HairOperator, bpy.types.Operator):
    """Bật/tắt cả chuỗi tóc. Không chọn xương tóc nào thì áp dụng cho tất cả"""
    bl_idname = "bone_helper.hair_toggle"
    bl_label = "Toggle Hair"

    chain: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def run(self, context, ob):
        chains = pick_chains(ob, self.chain)
        turn_on = not any(is_on(ls) for ls in chains.values())
        for ls in chains.values():
            for l in ls:
                l.con.mute = not turn_on
        settle(context, ob, only=set(chains))
        self.report({'INFO'}, T("Bật {n} chuỗi tóc" if turn_on else "Tắt {n} chuỗi tóc", n=len(chains)))


class BONEHELPER_OT_hair_reset(HairOperator, bpy.types.Operator):
    """Đưa cả chuỗi về pose lúc mới gắn và xoá đà chuyển động"""
    bl_idname = "bone_helper.hair_reset"
    bl_label = "Reset Hair"

    chain: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    every: bpy.props.BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        if properties.every:
            return T("Đưa tất cả xương về pose lúc mới gắn, dù đang chọn xương nào")
        return T(cls.__doc__)

    def run(self, context, ob):
        chains = pick_chains(ob, self.chain)
        if self.every:
            chains = get_chains(ob)
        for ls in chains.values():
            for l in ls:
                v = l.target[BASIS]
                l.pb.matrix_basis = Matrix([v[i:i + 4] for i in range(0, 16, 4)])
        settle(context, ob, only=set(chains), plain=True)
        self.report({'INFO'}, T("Đã reset {n} chuỗi tóc", n=len(chains)))


class BONEHELPER_OT_hair_remove(HairOperator, bpy.types.Operator):
    """Gỡ constraint và xương MCH do Physics Bone Helper tạo cho tóc"""
    bl_idname = "bone_helper.hair_remove"
    bl_label = "Remove Hair"

    chain: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def run(self, context, ob):
        C.require_editable(ob)
        chains = pick_chains(ob, self.chain)
        targets = []
        for ls in chains.values():
            for l in ls:
                targets.append(l.target.name)
                l.pb.constraints.remove(l.con)
        C.delete_bones(context, ob, targets, C.COLL_HAIR)
        ob.bone_helper.has_hair = bool(get_chains(ob))
        for key in [k for k in _state if k[0] == ob.session_uid]:
            del _state[key]
        C.refresh(context, ob)
        self.report({'INFO'}, T("Đã gỡ {n} chuỗi tóc", n=len(chains)))


classes = (BONEHELPER_OT_hair_add, BONEHELPER_OT_hair_select, BONEHELPER_OT_hair_toggle,
           BONEHELPER_OT_hair_reset, BONEHELPER_OT_hair_remove)
