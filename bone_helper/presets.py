"""Hair presets: named settings stored on the armature. Every chain points to one of them,
so editing a preset changes exactly the chains that use it.

Copy and paste go through the system clipboard as text, so they also work between files."""
import json
import math
import uuid

import bpy
from bpy.app.handlers import persistent
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty,
                       FloatVectorProperty, IntProperty, PointerProperty, StringProperty)

from . import arrow, collide, colours, common as C, hair, skirt
from .lang import T, tip

_quiet = False      # True while many settings change at once


def _refresh(self, context):
    if _quiet:
        return
    ob = self.id_data
    if not ob.bone_helper.has_hair:
        return
    hair.apply_influence(ob)
    if context.screen and context.screen.is_animation_playing:
        return      # the next frame picks the new value up without restarting the motion
    if ob.mode != 'EDIT' and ob.name in context.view_layer.objects:
        hair.settle(context, ob)


def _skirt_update(self, context):
    skirt.apply_weights(self.id_data)
    _refresh(self, context)     # tóc gắn trên xương váy cũng phải theo


def _collide_update(self, context):
    arrow.redraw()              # khối vẽ trên viewport đổi theo ngay
    _refresh(self, context)


def _colour_update(self, context):
    colours.paint(self.id_data)
    arrow.redraw()


def _colour(name, default, description):
    # COLOR_GAMMA: cùng kiểu với màu xương của Blender, nên ô màu và xương trông giống nhau.
    return FloatVectorProperty(name=name, default=default, min=0.0, max=1.0, size=3,
                               subtype='COLOR_GAMMA', description=tip(description),
                               update=_colour_update)


def _slider(name, default, description, update=None):
    return FloatProperty(name=name, default=default, min=0.0, max=1.0, subtype='FACTOR',
                         description=tip(description), update=update)


def _wind_strength():
    return FloatProperty(
        name="Sức gió", default=0.0, min=0.0, max=math.radians(180), subtype='ANGLE',
        description=tip("Gió thổi tóc nghiêng khỏi dáng gốc bao nhiêu. Tóc dừng lại khi đã "
                        "xuôi theo chiều gió"), update=_refresh)


class HairSettings:
    hair_strength: _slider("Độ mạnh", 1.0, "Mức Damped Track ảnh hưởng lên cả chuỗi", _refresh)
    hair_root: _slider("Ở gốc", 0.5, "Ảnh hưởng ở xương gốc so với ngọn (ngọn luôn 100%)",
                       _refresh)
    hair_stiffness: _slider("Độ cứng", 0.4, "Cao: tóc bật về dáng gốc nhanh. Thấp: mềm, trễ nhiều")
    hair_damping: _slider("Giảm đung đưa", 0.5, "Cao: dừng nhanh. Thấp: đung đưa lâu")
    hair_gravity: _slider("Trọng lực", 0.0, "Kéo tóc xuống. 0 giữ nguyên dáng tóc khi đứng yên")
    loop: BoolProperty(
        name="Loop", update=_refresh,
        description=tip("Tóc đung đưa theo sóng, lặp liền mạch theo Start/End của scene. "
                    "Khi bật, lò xo tạm ngưng"))
    loop_angle: FloatProperty(
        name="Biên độ", default=math.radians(12), min=0.0, max=math.radians(80),
        subtype='ANGLE', description=tip("Góc lệch tối đa ở ngọn tóc"), update=_refresh)
    loop_x: FloatProperty(
        name="Hướng X", default=1.0, min=-1.0, max=1.0, subtype='FACTOR', update=_refresh,
        description=tip("Sang hai bên (trục X). 1: đủ biên độ, 0: không đung đưa theo hướng này, -1: đủ biên độ nhưng bắt đầu từ phía ngược lại"))
    loop_y: FloatProperty(
        name="Hướng Y", default=0.0, min=-1.0, max=1.0, subtype='FACTOR', update=_refresh,
        description=tip("Trước sau (trục Y). 1: đủ biên độ, 0: không đung đưa theo hướng này, -1: đủ biên độ nhưng bắt đầu từ phía ngược lại. Khi dùng cả X và Y, ngọn tóc đi theo vòng bầu dục"))
    loop_cycles: IntProperty(
        name="Số nhịp", default=4, min=1, soft_max=20, max=200,
        description=tip("Số lần đung đưa trong một vòng. Luôn là số nguyên nên vòng lặp khít"),
        update=_refresh)
    loop_delay: _slider("Trễ về ngọn", 0.35, "Ngọn chậm hơn gốc bao nhiêu phần của một nhịp",
                        _refresh)
    loop_variation: _slider("Lệch giữa các xương", 0.3, "0: mọi chuỗi xương đung đưa cùng nhịp", _refresh)
    wind_shared: BoolProperty(
        name="Gió chung", default=False, update=_refresh,
        description=tip("Bật: preset này dùng gió chung, chỉnh một lần cho mọi preset đang bật "
                        "nút này. Tắt: preset này dùng gió riêng của nó"))
    wind_angle: _wind_strength()
    wind_direction: FloatProperty(
        name="Hướng gió", default=math.radians(90), min=-math.pi, max=math.pi, subtype='ANGLE',
        description=tip("Chiều gió thổi tới: 0° về +X, 90° về +Y (ra sau lưng nếu nhân vật "
                    "nhìn về -Y), -90° về -Y, 180° về -X"), update=_refresh)
    wind_lift: FloatProperty(
        name="Hất lên", default=0.0, min=math.radians(-90), max=math.radians(90),
        subtype='ANGLE', description=tip("Dương: gió hất tóc lên. Âm: gió ép tóc xuống"),
        update=_refresh)


SETTINGS = tuple(HairSettings.__annotations__)

TEMPLATES = {
    'DEFAULT': ("Mặc định", {}),
    'BANGS': ("Tóc mái", {"hair_strength": 0.6, "hair_root": 0.3, "hair_stiffness": 0.7,
                          "hair_damping": 0.6}),
    'LONG': ("Tóc dài mềm", {"hair_stiffness": 0.25, "hair_damping": 0.35}),
    'BREEZE': ("Gió nhẹ (Loop)", {"loop": True, "loop_angle": math.radians(10),
                                  "wind_angle": math.radians(15)}),
    'STRONG': ("Gió mạnh (Loop)", {"loop": True, "loop_angle": math.radians(18),
                                   "loop_cycles": 8, "loop_delay": 0.5, "loop_variation": 0.5,
                                   "wind_angle": math.radians(60)}),
}


class BONEHELPER_PG_preset(HairSettings, bpy.types.PropertyGroup):
    uid: StringProperty(options={'HIDDEN'})
    # Giá trị của bản cũ, chỉ còn để đổi sang Hướng X/Y khi mở file cũ.
    loop_direction: FloatProperty(options={'HIDDEN'})       # trước 1.23: một góc hướng
    loop_angle_y: FloatProperty(options={'HIDDEN'})         # 1.23: biên độ Y tính bằng góc


def upgrade_loop(angle, direction, angle_y):
    """Giá trị Loop của bản cũ -> các thiết lập mới, giữ nguyên độ rộng của chuyển động."""
    if angle_y:
        top = max(angle, angle_y)
        return {"loop_angle": top, "loop_x": angle / top, "loop_y": angle_y / top}
    return {"loop_x": math.cos(direction), "loop_y": math.sin(direction)}


class BONEHELPER_PG_bake(bpy.types.PropertyGroup):
    """Một cặp action gốc và bản bake của nó."""
    source: PointerProperty(type=bpy.types.Action)      # trống nếu lúc bake chưa có action
    slot: StringProperty()
    action: PointerProperty(type=bpy.types.Action)


class BONEHELPER_PG_collider(bpy.types.PropertyGroup):
    """Một khối va chạm. `name` là tên xương cơ thể mà khối bám theo."""
    on: BoolProperty(name="Bật khối", default=True, update=_collide_update,
                     description=tip("Bật/tắt riêng khối này"))
    shape: EnumProperty(name="Kiểu khối", items=collide.SHAPES, update=_collide_update,
                        description=tip("Capsule: viên nang chạy dọc theo xương. Sphere: quả cầu "
                                        "nằm ở giữa xương. Đổi lúc nào cũng được"))
    radius: FloatProperty(name="Bán kính", default=0.05, min=0.0, soft_max=0.5, step=0.1,
                          precision=3, subtype='DISTANCE', update=_collide_update,
                          description=tip("Độ dày của khối quanh xương. Nên bằng bề dày cơ thể "
                                          "ở chỗ đó"))
    offset: FloatVectorProperty(
        name="Vị trí", size=3, step=0.1, precision=3, subtype='TRANSLATION', unit='LENGTH',
        update=_collide_update,
        description=tip("Dời khối khỏi xương. X: trái phải, Y: trước sau, Z: lên xuống, tính theo "
                        "dáng gốc của nhân vật. Khi xương xoay, khối xoay theo"))


class BONEHELPER_PG_object(HairSettings, bpy.types.PropertyGroup):
    # The inherited settings are only read to convert files made before presets existed.
    has_hair: BoolProperty(options={'HIDDEN'})
    presets: CollectionProperty(type=BONEHELPER_PG_preset)
    bakes: CollectionProperty(type=BONEHELPER_PG_bake)
    bake_shown: BoolProperty(options={'HIDDEN'})    # constraint đã tắt để nhường cho bản bake
    bake_cyclic: BoolProperty(
        name="Nối vòng lặp", default=False,
        description=tip("Dùng cho clip lặp như đi bộ hoặc idle. Bake chạy lấy đà vài vòng trước "
                        "khi ghi, nên cuối clip nối khớp với đầu clip. Tắt với động tác chỉ "
                        "diễn một lần"))
    live_pose: StringProperty(options={'HIDDEN'})   # dáng xương trước khi bật bake, dạng JSON
    preset_index: IntProperty(name="Preset", update=arrow.redraw)
    # Gió chung, dành cho các preset đang bật Gió chung.
    wind_strength: _wind_strength()
    # wind_direction và wind_lift của gió chung thừa hưởng từ HairSettings.
    wind_split: BoolProperty(options={'HIDDEN'})    # đã theo cách chia gió từ bản 1.25
    wind_on: BoolProperty(options={'HIDDEN'})       # trước 1.26: một nút Gió chung cho cả rig
    wind_arrow: BoolProperty(
        name="Hướng gió", default=True, update=arrow.redraw,
        description=tip("Hiện mũi tên chỉ hướng gió, luôn vẽ đè lên nhân vật. Mũi tên nằm phía "
                        "trên các xương mà gió của preset đang chọn thổi vào. Mũi tên dài hơn "
                        "khi gió mạnh hơn, màu xám khi sức gió bằng 0. Không có trong ảnh "
                        "render"))
    colliders: CollectionProperty(type=BONEHELPER_PG_collider)
    collider_index: IntProperty(name="Khối va chạm", update=arrow.redraw)
    collide_on: BoolProperty(
        name="Va chạm", default=True, update=_collide_update,
        description=tip("Đẩy tóc và váy ra ngoài các khối bên dưới. Không xử lý các chuỗi xương chạm nhau"))
    collide_show: BoolProperty(
        name="Hiện khối", default=True, update=arrow.redraw,
        description=tip("Vẽ các khối va chạm trên viewport. Không có trong ảnh render"))
    colour_on: BoolProperty(
        name="Tô màu xương", default=True, update=_colour_update,
        description=tip("Tô màu các xương do addon gắn, thay cho màu xanh lá của constraint. "
                        "Xương bạn đã tự đặt màu ở Pose được giữ nguyên"))
    colour_swing: _colour("Đung đưa", (0.75, 0.3, 1.0), "Xương chỉ gắn Damped Track")
    colour_follow: _colour("Theo đùi / hông", (1.0, 0.9, 0.1),
                           "Xương váy chỉ đi theo đùi hoặc hông")
    colour_both: _colour("Cả hai", (1.0, 0.2, 0.4), "Xương váy vừa theo đùi vừa đung đưa")
    skirt_strength: _slider("Theo đùi", 1.0, "Mức váy xoay theo đùi", _skirt_update)
    skirt_back: _slider("Phía sau", 0.4, "Mức theo đùi của các chuỗi phía sau so với phía trước",
                        _skirt_update)


def active(bh):
    if not bh.presets:
        return None
    return bh.presets[min(max(bh.preset_index, 0), len(bh.presets) - 1)]


def _set(preset, values):
    """Set every setting: the given values, defaults for the rest."""
    global _quiet
    _quiet = True
    try:
        for name in SETTINGS:
            if name in values:
                setattr(preset, name, values[name])
            else:
                preset.property_unset(name)
    finally:
        _quiet = False


def create(bh, name, values):
    taken = {p.name for p in bh.presets}
    unique, n = name, 2
    while unique in taken:
        unique, n = f"{name} {n}", n + 1
    preset = bh.presets.add()
    preset.uid = uuid.uuid4().hex[:12]
    preset.name = unique
    _set(preset, values)
    bh.preset_index = len(bh.presets) - 1
    return preset


def ensure(ob):
    """The active preset. Makes the first one from the settings older versions stored."""
    bh = ob.bone_helper
    if not bh.presets:
        old = {n: getattr(bh, n) for n in SETTINGS if bh.is_property_set(n)}
        create(bh, T("Thiết lập cũ") if old else T("Mặc định"), old)
    return active(bh)


def add_to(ob, name, values):
    """New preset. On a rig without hair yet it is the first one and used by new chains."""
    if ob.bone_helper.has_hair:
        ensure(ob)
    return create(ob.bone_helper, name, values)


def require_active(ob):
    if ob.bone_helper.has_hair:
        ensure(ob)
    preset = active(ob.bone_helper)
    if preset is None:
        raise C.UserError(T("Chưa có preset nào"))
    return preset


def split_wind(bh):
    """Trước 1.25, hướng gió luôn chung, sức gió theo preset, và nút Gió chung tắt hẳn gió.
    Đổi sang cách chia mới mà không làm đổi chuyển động."""
    global _quiet
    was_on = bh.wind_on if bh.is_property_set("wind_on") else True      # mặc định cũ là bật
    powers = [p.wind_angle for p in bh.presets]
    _quiet = True
    try:
        for p in bh.presets:
            p.wind_direction, p.wind_lift = bh.wind_direction, bh.wind_lift
        if was_on:      # sức gió khác nhau thì phải dùng gió riêng
            shared, bh.wind_strength = len(set(powers)) == 1, max(powers)
        else:           # gió đã tắt: gió chung bằng 0, sức gió của từng preset vẫn còn
            shared, bh.wind_strength = any(powers), 0.0
        bh.wind_split = True
    finally:
        _quiet = False
    share_wind(bh, shared)


def share_wind(bh, shared):
    """Bản 1.25 có một nút Gió chung cho cả rig: chuyển giá trị của nó về từng preset."""
    global _quiet
    _quiet = True
    try:
        for p in bh.presets:
            p.wind_shared = shared
        bh.wind_on = False
    finally:
        _quiet = False


@persistent
def convert_old(*_):
    for ob in bpy.data.objects:
        if ob.type == 'ARMATURE' and ob.bone_helper.has_hair and not ob.bone_helper.presets \
                and not ob.library:
            ensure(ob)
        if ob.type == 'ARMATURE' and not ob.library:
            for p in ob.bone_helper.presets:
                if p.loop_direction or p.loop_angle_y:
                    for name, value in upgrade_loop(p.loop_angle, p.loop_direction,
                                                    p.loop_angle_y).items():
                        setattr(p, name, value)
                    p.property_unset("loop_direction")
                    p.property_unset("loop_angle_y")
            if ob.bone_helper.has_hair and not ob.bone_helper.wind_split:
                split_wind(ob.bone_helper)
            elif ob.bone_helper.wind_on:
                share_wind(ob.bone_helper, True)
        # File làm từ bản cũ: tô màu cho các xương đã gắn sẵn.
        if ob.type == 'ARMATURE' and ob.pose and not ob.library:
            colours.paint(ob)


_last_bone = None       # (armature, xương active) ở lần kiểm tra trước


@persistent
def follow_selection(*_):
    """Chọn một xương tóc thì danh sách preset nhảy sang preset của lọn đó.

    Chỉ chạy khi xương active vừa đổi, nên bạn vẫn chọn được preset khác trong danh sách
    để gán cho lọn đang chọn.
    """
    global _last_bone
    ob = bpy.context.active_object
    if ob is None or ob.type != 'ARMATURE' or ob.mode != 'POSE' or not ob.bone_helper.presets:
        return
    bone = ob.data.bones.active
    key = (ob.session_uid, bone.name if bone else None)
    if key == _last_bone:
        return
    _last_bone = key
    bh = ob.bone_helper
    for links in hair.get_chains(ob).values():
        if any(l.pb.name == key[1] for l in links):
            uid = hair.settings_of(bh, links).uid
            index = [p.uid for p in bh.presets].index(uid)
            if index != bh.preset_index:
                bh.preset_index = index
            return


def assign(context, ob, chains, preset):
    for links in chains.values():
        for l in links:
            l.target[hair.PRESET] = preset.uid
    ob.bone_helper.preset_index = [p.uid for p in ob.bone_helper.presets].index(preset.uid)
    hair.apply_influence(ob)
    hair.settle(context, ob)


_items = []     # Blender needs Python to keep the enum strings alive


def _preset_items(self, context):
    ob = context.active_object if context else None
    _items[:] = [(p.uid, p.name, "") for p in ob.bone_helper.presets] if ob else []
    return _items


class BONEHELPER_OT_preset_assign(hair.HairOperator, bpy.types.Operator):
    """Preset chuỗi xương này đang dùng. Bấm để đổi"""
    bl_idname = "bone_helper.preset_assign"
    bl_label = "Change Preset"

    preset: EnumProperty(name="Preset", items=_preset_items)
    chain: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def run(self, context, ob):
        preset = next((p for p in ob.bone_helper.presets if p.uid == self.preset), None)
        if preset is None or not self.chain:
            raise C.UserError(T("Không tìm thấy preset hoặc chuỗi xương này"))
        assign(context, ob, hair.pick_chains(ob, self.chain), preset)


class BONEHELPER_OT_preset_assign_selected(hair.HairOperator, bpy.types.Operator):
    """Cho các xương đang chọn (cả chuỗi của chúng) dùng preset đang chọn trong danh sách. Xương chưa có vật lý sẽ được thêm luôn"""
    bl_idname = "bone_helper.preset_assign_selected"
    bl_label = "Assign to Selected Strands"

    def run(self, context, ob):
        preset = ensure(ob)
        picked = {pb.name for pb in C.selected_bones(ob)}
        if not picked:
            raise C.UserError(T("Hãy chọn xương muốn gán preset"))
        uid, new = preset.uid, 0
        before = hair.get_chains(ob)
        cids = {cid for cid, ls in before.items() if any(l.pb.name in picked for l in ls)}
        if picked - {l.pb.name for ls in before.values() for l in ls}:
            # Có xương chưa gắn: làm như nút Thêm Vật lý. Nếu các xương đó không gắn được thêm
            # thì chỉ báo lỗi khi cũng không có lọn nào để gán preset.
            try:
                new = hair.attach(context, ob, True)[0]
            except C.UserError:
                if not cids:
                    raise
        # Đọc lại sau khi gắn, vì Edit Mode làm các tham chiếu xương cũ mất hiệu lực.
        chains = {cid: ls for cid, ls in hair.get_chains(ob).items()
                  if cid in cids or cid not in before}
        preset = next(p for p in ob.bone_helper.presets if p.uid == uid)
        assign(context, ob, chains, preset)
        if new:
            self.report({'INFO'}, T("{n} chuỗi xương dùng preset '{name}', trong đó {new} chuỗi vừa được thêm vật lý",
                                    n=len(chains), name=preset.name, new=new))
        else:
            self.report({'INFO'}, T("{n} chuỗi xương dùng preset '{name}'", n=len(chains),
                                    name=preset.name))


class BONEHELPER_OT_preset_add(hair.HairOperator, bpy.types.Operator):
    """Thêm preset từ mẫu này"""
    bl_idname = "bone_helper.preset_add"
    bl_label = "Add Preset"

    template: EnumProperty(items=[(k, k.title(), "") for k in TEMPLATES])

    def run(self, context, ob):
        name, values = TEMPLATES[self.template]
        add_to(ob, T(name), values)


class BONEHELPER_OT_preset_duplicate(hair.HairOperator, bpy.types.Operator):
    """Nhân đôi preset đang chọn"""
    bl_idname = "bone_helper.preset_duplicate"
    bl_label = "Duplicate Preset"

    def run(self, context, ob):
        src = require_active(ob)
        create(ob.bone_helper, src.name, {n: getattr(src, n) for n in SETTINGS})


def get_clipboard():
    return bpy.context.window_manager.clipboard


def set_clipboard(text):
    bpy.context.window_manager.clipboard = text


def to_text(preset):
    return json.dumps({"bone_helper_preset": 1, "name": preset.name,
                       "values": {n: getattr(preset, n) for n in SETTINGS}},
                      ensure_ascii=False, indent=1)


def from_text(text):
    """(name, values) from copied text. The clipboard can hold anything, so check it all."""
    try:
        data = json.loads(text)
        if "bone_helper_preset" not in data or not isinstance(data["values"], dict):
            raise ValueError
        values = {}
        for name in SETTINGS:
            if name in data["values"]:
                value = data["values"][name]
                kind = type(BONEHELPER_PG_preset.bl_rna.properties[name].default)
                if not isinstance(value, (bool, int, float)) or not math.isfinite(value):
                    raise ValueError
                values[name] = kind(value)
        # Text copy từ bản cũ.
        direction, angle_y = (data["values"].get(n) for n in ("loop_direction", "loop_angle_y"))
        if direction or angle_y:
            values.update(upgrade_loop(values["loop_angle"], direction or 0.0, angle_y))
        return str(data["name"]).strip() or "Preset", values
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise C.UserError(T("Clipboard không có preset của Physics Bone Helper. "
                            "Hãy bấm Copy giá trị trước")) from None


class BONEHELPER_OT_preset_copy(hair.HairOperator, bpy.types.Operator):
    """Copy thông số của preset đang chọn vào clipboard, để dán sang rig hoặc file khác"""
    bl_idname = "bone_helper.preset_copy"
    bl_label = "Copy Preset Values"
    bl_options = {'REGISTER'}

    def run(self, context, ob):
        preset = require_active(ob)
        set_clipboard(to_text(preset))
        self.report({'INFO'}, T("Đã copy preset '{name}'. Sang rig khác rồi bấm Dán",
                                name=preset.name))


class BONEHELPER_OT_preset_paste_new(hair.HairOperator, bpy.types.Operator):
    """Dán thông số từ clipboard thành một preset mới"""
    bl_idname = "bone_helper.preset_paste_new"
    bl_label = "Paste as New Preset"

    def run(self, context, ob):
        preset = add_to(ob, *from_text(get_clipboard()))
        self.report({'INFO'}, T("Đã dán preset '{name}'", name=preset.name))


class BONEHELPER_OT_preset_paste_over(hair.HairOperator, bpy.types.Operator):
    """Dán thông số từ clipboard đè lên preset đang chọn, giữ nguyên tên"""
    bl_idname = "bone_helper.preset_paste_over"
    bl_label = "Paste over Preset"

    def run(self, context, ob):
        preset = require_active(ob)
        name, values = from_text(get_clipboard())
        _set(preset, values)
        hair.apply_influence(ob)
        hair.settle(context, ob)
        self.report({'INFO'}, T("Đã dán preset '{name}'", name=name))


class BONEHELPER_OT_preset_remove(hair.HairOperator, bpy.types.Operator):
    """Xoá preset đang chọn. Các xương đang dùng nó chuyển sang preset đầu danh sách"""
    bl_idname = "bone_helper.preset_remove"
    bl_label = "Delete Preset"

    def run(self, context, ob):
        bh = ob.bone_helper
        require_active(ob)
        if len(bh.presets) < 2:
            raise C.UserError(T("Cần giữ lại ít nhất một preset"))
        gone = active(bh).uid
        index = [p.uid for p in bh.presets].index(gone)
        bh.presets.remove(index)
        bh.preset_index = max(0, index - 1)
        for links in hair.get_chains(ob).values():
            for l in links:
                if l.target.get(hair.PRESET) == gone:
                    l.target[hair.PRESET] = bh.presets[0].uid
        hair.apply_influence(ob)
        hair.settle(context, ob)


class BONEHELPER_OT_preset_default(hair.HairOperator, bpy.types.Operator):
    """Đưa mọi thông số của preset đang chọn về mặc định"""
    bl_idname = "bone_helper.preset_default"
    bl_label = "Reset Preset Values"

    def run(self, context, ob):
        _set(require_active(ob), {})
        hair.apply_influence(ob)
        hair.settle(context, ob)


class BONEHELPER_OT_select_preset(hair.HairOperator, bpy.types.Operator):
    """Chọn mọi xương dùng cùng preset với các xương đang chọn"""
    bl_idname = "bone_helper.select_preset"
    bl_label = "PBH Preset"

    def run(self, context, ob):
        bh = ob.bone_helper
        picked = {pb.name for pb in C.selected_bones(ob)}
        groups = {}         # uid của preset -> các xương dùng preset đó
        wanted = set()      # uid của những preset có xương đang được chọn
        for links in hair.get_chains(ob).values():
            uid = hair.settings_of(bh, links).uid
            groups.setdefault(uid, []).extend(l.pb for l in links)
            if any(l.pb.name in picked for l in links):
                wanted.add(uid)
        if not wanted:
            raise C.UserError(T("Hãy chọn một xương có dùng preset trước"))
        # Giống các mục khác của Select Grouped: bỏ chọn xương ngoài nhóm, bỏ qua xương đang ẩn.
        names = {pb.name for uid in wanted for pb in groups[uid] if C.is_visible(pb)}
        for pb in ob.pose.bones:
            pb.select = pb.name in names
        self.report({'INFO'}, T("Đã chọn {n} xương dùng preset '{name}'", n=len(names),
                                name=", ".join(p.name for p in bh.presets if p.uid in wanted)))


class BONEHELPER_MT_select_grouped(bpy.types.Menu):
    bl_label = "Select Grouped"

    def draw(self, context):
        self.layout.operator_enum("pose.select_grouped", "type")    # các mục gốc của Blender
        self.layout.separator()
        self.layout.operator("bone_helper.select_preset")


class BONEHELPER_OT_select_grouped(bpy.types.Operator):
    # Menu Shift G của Blender không cho addon chèn thêm mục, nên addon mở menu riêng có đủ các
    # mục gốc. Rig không có tóc của addon thì poll sai, và Shift G mở menu gốc như thường.
    bl_idname = "bone_helper.select_grouped"
    bl_label = "Select Grouped"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        return (ob is not None and ob.type == 'ARMATURE' and ob.mode == 'POSE'
                and ob.bone_helper.has_hair)

    def execute(self, context):
        return bpy.ops.wm.call_menu(name="BONEHELPER_MT_select_grouped")


class BONEHELPER_MT_preset_add(bpy.types.Menu):
    bl_label = "Add Preset"

    def draw(self, context):
        for key, (name, _) in TEMPLATES.items():
            self.layout.operator("bone_helper.preset_add", text=T(name)).template = key


class BONEHELPER_UL_presets(bpy.types.UIList):
    usage = {}      # preset uid -> number of chains, filled in by the panel

    def draw_item(self, context, layout, data, item, icon, active_data, active_property, index):
        row = layout.row()
        row.prop(item, "name", text="", emboss=False, icon='PRESET')
        count = self.usage.get(item.uid, 0)
        sub = row.row()
        sub.alignment = 'RIGHT'
        sub.label(text=T("{n} chuỗi", n=count) if count else "")


classes = (BONEHELPER_PG_preset, BONEHELPER_PG_bake, BONEHELPER_PG_collider, BONEHELPER_PG_object, BONEHELPER_OT_preset_assign,
           BONEHELPER_OT_preset_assign_selected, BONEHELPER_OT_preset_add,
           BONEHELPER_OT_preset_duplicate, BONEHELPER_OT_preset_copy,
           BONEHELPER_OT_preset_paste_new, BONEHELPER_OT_preset_paste_over,
           BONEHELPER_OT_preset_remove, BONEHELPER_OT_preset_default,
           BONEHELPER_OT_select_preset, BONEHELPER_MT_select_grouped,
           BONEHELPER_OT_select_grouped, BONEHELPER_MT_preset_add, BONEHELPER_UL_presets)

_keys = []      # phím tắt addon đã thêm, để gỡ khi tắt addon
# blend_import_post: rig cũ được append vào file đang mở cũng cần đổi.
_handlers = ("load_post", "undo_post", "redo_post", "blend_import_post")


def register():
    for name in _handlers:
        getattr(bpy.app.handlers, name).append(convert_old)
    bpy.app.handlers.depsgraph_update_post.append(follow_selection)
    # bpy.data is not available yet while add-ons register.
    bpy.app.timers.register(convert_old, first_interval=0.0)
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig:           # không có khi Blender chạy nền
        keymap = keyconfig.keymaps.new(name="Pose")
        _keys.append((keymap, keymap.keymap_items.new(
            "bone_helper.select_grouped", 'G', 'PRESS', shift=True)))


def unregister():
    for keymap, item in _keys:
        keymap.keymap_items.remove(item)
    _keys.clear()
    bpy.app.handlers.depsgraph_update_post.remove(follow_selection)
    for name in _handlers:
        getattr(bpy.app.handlers, name).remove(convert_old)
    if bpy.app.timers.is_registered(convert_old):
        bpy.app.timers.unregister(convert_old)
