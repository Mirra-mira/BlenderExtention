"""Hair presets: named settings stored on the armature. Every chain points to one of them,
so editing a preset changes exactly the chains that use it.

Copy and paste go through the system clipboard as text, so they also work between files."""
import json
import math
import uuid

import bpy
from bpy.app.handlers import persistent
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty,
                       IntProperty, PointerProperty, StringProperty)

from . import arrow, common as C, hair, skirt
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


def _slider(name, default, description, update=None):
    return FloatProperty(name=name, default=default, min=0.0, max=1.0, subtype='FACTOR',
                         description=tip(description), update=update)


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
    loop_cycles: IntProperty(
        name="Số nhịp", default=4, min=1, soft_max=20, max=200,
        description=tip("Số lần đung đưa trong một vòng. Luôn là số nguyên nên vòng lặp khít"),
        update=_refresh)
    loop_delay: _slider("Trễ về ngọn", 0.35, "Ngọn chậm hơn gốc bao nhiêu phần của một nhịp",
                        _refresh)
    loop_direction: FloatProperty(
        name="Hướng", default=0.0, min=-math.pi, max=math.pi, subtype='ANGLE',
        description=tip("0°: sang hai bên (trục X). 90°: trước sau (trục Y)"), update=_refresh)
    loop_variation: _slider("Lệch giữa các lọn", 0.3, "0: mọi lọn đung đưa cùng nhịp", _refresh)
    wind_angle: FloatProperty(
        name="Sức gió", default=0.0, min=0.0, max=math.radians(180), subtype='ANGLE',
        description=tip("Gió thổi tóc nghiêng khỏi dáng gốc bao nhiêu. Tóc dừng lại khi đã "
                    "xuôi theo chiều gió"), update=_refresh)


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


class BONEHELPER_PG_bake(bpy.types.PropertyGroup):
    """Một cặp action gốc và bản bake của nó."""
    source: PointerProperty(type=bpy.types.Action)      # trống nếu lúc bake chưa có action
    slot: StringProperty()
    action: PointerProperty(type=bpy.types.Action)


class BONEHELPER_PG_object(HairSettings, bpy.types.PropertyGroup):
    # The inherited settings are only read to convert files made before presets existed.
    has_hair: BoolProperty(options={'HIDDEN'})
    presets: CollectionProperty(type=BONEHELPER_PG_preset)
    bakes: CollectionProperty(type=BONEHELPER_PG_bake)
    bake_shown: BoolProperty(options={'HIDDEN'})    # constraint đã tắt để nhường cho bản bake
    live_pose: StringProperty(options={'HIDDEN'})   # dáng xương trước khi bật bake, dạng JSON
    preset_index: IntProperty(name="Preset", update=arrow.redraw)
    # Công tắc gió chung cho cả rig. Mặc định bật để file cũ giữ nguyên chuyển động.
    wind_on: BoolProperty(
        name="Gió chung", default=True, update=_refresh,
        description=tip("Bật/tắt gió cho mọi lọn tóc. Khi tắt, tóc chuyển động như bình thường "
                        "và sức gió của từng preset vẫn được giữ lại"))
    wind_direction: FloatProperty(
        name="Hướng gió", default=math.radians(90), min=-math.pi, max=math.pi, subtype='ANGLE',
        description=tip("Chiều gió thổi tới: 0° về +X, 90° về +Y (ra sau lưng nếu nhân vật "
                    "nhìn về -Y), -90° về -Y, 180° về -X"), update=_refresh)
    wind_lift: FloatProperty(
        name="Hất lên", default=0.0, min=math.radians(-90), max=math.radians(90),
        subtype='ANGLE', description=tip("Dương: gió hất tóc lên. Âm: gió ép tóc xuống"),
        update=_refresh)
    wind_arrow: BoolProperty(
        name="Mũi tên", default=True, update=arrow.redraw,
        description=tip("Hiện mũi tên chỉ chiều gió phía trên đầu. Mũi tên dài hơn khi gió của "
                    "preset đang chỉnh mạnh hơn, màu xám khi sức gió bằng 0. Không có trong "
                    "ảnh render"))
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


@persistent
def convert_old(*_):
    for ob in bpy.data.objects:
        if ob.type == 'ARMATURE' and ob.bone_helper.has_hair and not ob.bone_helper.presets \
                and not ob.library:
            ensure(ob)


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
    """Preset lọn tóc này đang dùng. Bấm để đổi"""
    bl_idname = "bone_helper.preset_assign"
    bl_label = "Change Preset"

    preset: EnumProperty(name="Preset", items=_preset_items)
    chain: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def run(self, context, ob):
        preset = next((p for p in ob.bone_helper.presets if p.uid == self.preset), None)
        if preset is None or not self.chain:
            raise C.UserError(T("Không tìm thấy preset hoặc lọn tóc này"))
        assign(context, ob, hair.pick_chains(ob, self.chain), preset)


class BONEHELPER_OT_preset_assign_selected(hair.HairOperator, bpy.types.Operator):
    """Cho các lọn có xương đang chọn dùng preset đang chọn trong danh sách"""
    bl_idname = "bone_helper.preset_assign_selected"
    bl_label = "Assign to Selected Strands"

    def run(self, context, ob):
        preset = ensure(ob)
        picked = {pb.name for pb in C.selected_bones(ob)}
        chains = {cid: ls for cid, ls in hair.get_chains(ob).items()
                  if any(l.pb.name in picked for l in ls)}
        if not chains:
            raise C.UserError(T("Hãy chọn một xương của lọn tóc muốn gán preset"))
        assign(context, ob, chains, preset)
        self.report({'INFO'}, T("{n} lọn dùng preset '{name}'", n=len(chains), name=preset.name))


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
    """Xoá preset đang chọn. Các lọn đang dùng nó chuyển sang preset đầu danh sách"""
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
        sub.label(text=T("{n} lọn", n=count) if count else "")


classes = (BONEHELPER_PG_preset, BONEHELPER_PG_bake, BONEHELPER_PG_object, BONEHELPER_OT_preset_assign,
           BONEHELPER_OT_preset_assign_selected, BONEHELPER_OT_preset_add,
           BONEHELPER_OT_preset_duplicate, BONEHELPER_OT_preset_copy,
           BONEHELPER_OT_preset_paste_new, BONEHELPER_OT_preset_paste_over,
           BONEHELPER_OT_preset_remove, BONEHELPER_OT_preset_default,
           BONEHELPER_MT_preset_add, BONEHELPER_UL_presets)

_handlers = ("load_post", "undo_post", "redo_post")


def register():
    for name in _handlers:
        getattr(bpy.app.handlers, name).append(convert_old)
    bpy.app.handlers.depsgraph_update_post.append(follow_selection)
    # bpy.data is not available yet while add-ons register.
    bpy.app.timers.register(convert_old, first_interval=0.0)


def unregister():
    bpy.app.handlers.depsgraph_update_post.remove(follow_selection)
    for name in _handlers:
        getattr(bpy.app.handlers, name).remove(convert_old)
    if bpy.app.timers.is_registered(convert_old):
        bpy.app.timers.unregister(convert_old)
