bl_info = {
    "name": "Physics Bone Helper",
    "author": "chinhdatmola",
    "version": (1, 10, 1),
    "blender": (5, 2, 0),
    "location": "View3D > Sidebar (N) > Physics Bone Helper",
    "description": "Hair that lags, loops and reacts to wind; skirts that follow the thighs",
    "category": "Rigging",
}

if "common" in locals():
    import importlib
    lang = importlib.reload(lang)
    common = importlib.reload(common)
    hair = importlib.reload(hair)
    skirt = importlib.reload(skirt)
    arrow = importlib.reload(arrow)
    presets = importlib.reload(presets)
    bake = importlib.reload(bake)
else:
    from . import arrow, bake, common, hair, lang, presets, skirt

import bpy
from bpy.props import EnumProperty, PointerProperty, StringProperty

from .lang import T, localize, prop, tip


def _language_changed(self, context):
    arrow.redraw()
    # Classes must not be replaced while one of their own callbacks may be running.
    if not bpy.app.timers.is_registered(relocalize):
        bpy.app.timers.register(relocalize, first_interval=0.0)


class BONEHELPER_AP_preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    language: EnumProperty(
        name="Language / Ngôn ngữ", default='VI', update=_language_changed,
        items=[('EN', "English", "Show Physics Bone Helper in English"),
               ('VI', "Tiếng Việt", "Hiện Physics Bone Helper bằng tiếng Việt")])

    def draw(self, context):
        self.layout.row().prop(self, "language", expand=True)


class BONEHELPER_PG_scene(bpy.types.PropertyGroup):
    rig: PointerProperty(name="Rig", type=bpy.types.Object,
                         description=tip("Armature chứa xương đùi"),
                         poll=lambda self, ob: ob.type == 'ARMATURE')
    thigh_l: StringProperty(name="Đùi trái")
    thigh_r: StringProperty(name="Đùi phải")
    hip: StringProperty(name="Hông",
                        description=tip("Chỉ cần khi xương váy chưa là con của hông"))


class BonePanel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Physics Bone Helper"

    def ready(self, context):
        ob = context.active_object
        if ob is None or ob.type != 'ARMATURE':
            self.layout.label(text=T("Hãy chọn một Armature"), icon='INFO')
        elif ob.mode != 'POSE':
            self.layout.label(text=T("Hãy vào Pose Mode"), icon='INFO')
        else:
            return ob
        return None


class BONEHELPER_PT_language(BonePanel, bpy.types.Panel):
    bl_label = "Language / Ngôn ngữ"
    bl_order = 0

    def draw(self, context):
        prefs = context.preferences.addons[__package__].preferences
        self.layout.row(align=True).prop(prefs, "language", expand=True)


class BONEHELPER_PT_hair(BonePanel, bpy.types.Panel):
    bl_label = ""
    bl_order = 2

    def draw_header(self, context):
        self.layout.label(text=T("Tóc"))

    def draw(self, context):
        ob = self.ready(context)
        if ob is None:
            return
        layout = self.layout
        # Khi dùng bản bake, mọi ô chỉnh tóc khoá lại vì chúng không có tác dụng lên keyframe.
        baked = hair.current_bake(ob) is not None
        if baked:
            layout.label(text=T("Tắt Dùng bake để chỉnh"), icon='INFO')
        layout = layout.column()
        layout.enabled = not baked
        layout.operator("bone_helper.hair_add", text=T("Gắn Damped Track"), icon='CON_TRACKTO')
        chains = hair.get_chains(ob)
        if chains:
            self.draw_chains(layout, ob.bone_helper, chains)
        else:
            layout.label(text=T("Chọn xương gốc từng lọn rồi bấm nút"), icon='INFO')
        self.draw_presets(layout, ob.bone_helper, chains)
        preset = presets.active(ob.bone_helper)
        if preset is not None:
            self.draw_settings(context, layout, ob.bone_helper, preset)

    def draw_chains(self, layout, bh, chains):
        on = any(hair.is_on(ls) for ls in chains.values())
        row = layout.row(align=True)
        row.operator("bone_helper.hair_toggle", text=T("Bật / Tắt"),
                     icon='HIDE_OFF' if on else 'HIDE_ON')
        row.operator("bone_helper.hair_reset", text="Reset", icon='LOOP_BACK')
        row.operator("bone_helper.hair_remove", text=T("Gỡ bỏ"), icon='TRASH')
        layout.operator("bone_helper.hair_reset", text="Reset All",
                        icon='FILE_REFRESH').every = True

        picked = [ls for ls in chains.values() if hair.is_selected(ls)]
        if picked:
            # Xương active quyết định preset đang chỉnh, nên ưu tiên hiện tên lọn của nó.
            active = self.active_links(picked)
            text = T("Đang chọn: {name}", name=active[0].pb.name)
            if len(picked) > 1:
                text = T("Đang chọn: {name} và {n} lọn khác", name=active[0].pb.name,
                         n=len(picked) - 1)
            layout.label(text=text, icon='BONE_DATA')
        else:
            layout.label(text=T("Chưa chọn lọn tóc nào"), icon='BONE_DATA')

        col = layout.box().column(align=True)
        for cid, links in chains.items():
            row = col.row(align=True)
            row.operator("bone_helper.hair_toggle", text="", emboss=False,
                         icon='CHECKBOX_HLT' if hair.is_on(links) else 'CHECKBOX_DEHLT').chain = cid
            split = row.split(factor=0.55, align=True)
            # Nút sáng lên khi lọn có xương đang chọn; bấm vào thì chọn lọn đó.
            split.operator("bone_helper.hair_select", text=f"{links[0].pb.name} ({len(links)})",
                           depress=hair.is_selected(links)).chain = cid
            split.operator_menu_enum(
                "bone_helper.preset_assign", "preset",
                text=hair.settings_of(bh, links).name or T("Chọn preset")).chain = cid
            row.operator("bone_helper.hair_reset", text="", emboss=False,
                         icon='LOOP_BACK').chain = cid
            row.operator("bone_helper.hair_remove", text="", emboss=False, icon='X').chain = cid

    @staticmethod
    def active_links(picked):
        bone = bpy.context.active_pose_bone
        return next((ls for ls in picked if any(l.pb == bone for l in ls)), picked[0])

    def draw_presets(self, layout, bh, chains):
        usage = {}
        if bh.presets:
            for links in chains.values():
                uid = hair.settings_of(bh, links).uid
                usage[uid] = usage.get(uid, 0) + 1
        presets.BONEHELPER_UL_presets.usage = usage

        layout.label(text="Preset", icon='PRESET')
        row = layout.row()
        row.template_list("BONEHELPER_UL_presets", "", bh, "presets", bh, "preset_index", rows=4)
        col = row.column(align=True)
        col.menu("BONEHELPER_MT_preset_add", text="", icon='ADD')
        col.operator("bone_helper.preset_remove", text="", icon='REMOVE')
        col.separator()
        col.operator("bone_helper.preset_duplicate", text="", icon='DUPLICATE')
        col.operator("bone_helper.preset_default", text="", icon='LOOP_BACK')
        col = layout.column(align=True)
        col.operator("bone_helper.preset_copy", text=T("Copy giá trị"), icon='COPYDOWN')
        row = col.row(align=True)
        row.operator("bone_helper.preset_paste_new", text=T("Dán mới"), icon='PASTEDOWN')
        row.operator("bone_helper.preset_paste_over", text=T("Dán đè"))
        if chains and bh.presets:
            layout.operator("bone_helper.preset_assign_selected",
                            text=T("Gán cho lọn đang chọn"), icon='CHECKMARK')

    def draw_settings(self, context, layout, bh, s):
        col = layout.column(align=True)
        col.label(text=T("Chỉnh: {name}", name=s.name))
        for name in ("hair_strength", "hair_root"):
            prop(col, s, name)
        # Các ô về gió mờ đi khi tắt gió, nhưng vẫn chỉnh được.
        row = col.row(align=True)
        row.active = bh.wind_on
        prop(row, s, "wind_angle")
        prop(layout, s, "loop", icon='FILE_REFRESH', toggle=True)
        col = layout.column(align=True)
        if s.loop:
            for name in ("loop_angle", "loop_cycles", "loop_delay", "loop_direction",
                         "loop_variation"):
                prop(col, s, name)
            scene = context.scene
            length = scene.frame_end - scene.frame_start + 1
            seconds = length * scene.render.fps_base / scene.render.fps / s.loop_cycles
            layout.label(text=T("Vòng {frames} frame, mỗi nhịp {seconds:.1f} giây",
                                frames=length, seconds=seconds), icon='TIME')
        else:
            for name in ("hair_stiffness", "hair_damping", "hair_gravity"):
                prop(col, s, name)
            layout.label(text=T("Bấm Play (Space) để thấy độ trễ"), icon='PLAY')

        row = layout.row(align=True)
        prop(row, bh, "wind_on", toggle=True, icon='FORCE_WIND')
        sub = row.row(align=True)
        sub.active = bh.wind_on
        sub.prop(bh, "wind_arrow", text=T("Mũi tên"), toggle=True,
                 icon='HIDE_OFF' if bh.wind_arrow else 'HIDE_ON')
        col = layout.column(align=True)
        col.active = bh.wind_on
        prop(col, bh, "wind_direction")
        prop(col, bh, "wind_lift")


class BONEHELPER_PT_skirt(BonePanel, bpy.types.Panel):
    bl_label = ""
    bl_order = 3

    def draw_header(self, context):
        self.layout.label(text=T("Váy"))

    def draw(self, context):
        ob = self.ready(context)
        if ob is None:
            return
        layout = self.layout
        if hair.current_bake(ob) is not None:
            layout.label(text=T("Tắt Dùng bake để chỉnh"), icon='INFO')
            layout = layout.column()
            layout.enabled = False
        picks = context.scene.bone_helper
        col = layout.column(align=True)
        col.prop(picks, "rig")
        for slot in ("thigh_l", "thigh_r", "hip"):
            row = col.row(align=True)
            if picks.rig:
                row.prop_search(picks, slot, picks.rig.data, "bones", icon='BONE_DATA',
                                text=T(picks.bl_rna.properties[slot].name))
            else:
                prop(row, picks, slot)
            row.operator("bone_helper.skirt_pick", text="", icon='EYEDROPPER').slot = slot

        layout.operator("bone_helper.skirt_add", text=T("Tạo MCH Skirt Rotation"),
                        icon='CON_ROTLIKE')
        roots = skirt.chain_roots(ob)
        if not roots:
            layout.label(text=T("Chọn các xương váy rồi bấm nút"), icon='INFO')
            return
        row = layout.row(align=True)
        row.operator("bone_helper.skirt_toggle", text=T("Bật / Tắt"),
                     icon='HIDE_OFF' if skirt.is_on(ob) else 'HIDE_ON')
        row.operator("bone_helper.skirt_remove", text=T("Gỡ hết"), icon='TRASH')
        layout.operator("bone_helper.skirt_remove", text=T("Gỡ xương đang chọn"),
                        icon='X').selected = True
        col = layout.column(align=True)
        prop(col, ob.bone_helper, "skirt_strength")
        prop(col, ob.bone_helper, "skirt_back")
        layout.label(text=T("Đang gắn: {n} xương", n=len(roots)), icon='CHECKMARK')
        coll = ob.data.collections_all.get(common.COLL_SKIRT)
        if coll:
            layout.prop(coll, "is_visible", text=T("Hiện xương MCH"))


class BONEHELPER_PT_bake(BonePanel, bpy.types.Panel):
    bl_label = "Bake"
    bl_order = 1        # nằm trên mục Tóc vì danh sách lọn có thể rất dài

    def draw(self, context):
        ob = self.ready(context)
        if ob is None:
            return
        layout = self.layout
        scene = context.scene
        baked = hair.current_bake(ob) is not None
        has_bake = baked or bake.find(ob) is not None
        row = layout.row(align=True)
        sub = row.row(align=True)
        sub.enabled = not baked
        sub.operator("bone_helper.bake", icon='REC', text=T("Bake lại") if has_bake else "Bake")
        sub = row.row(align=True)
        sub.enabled = has_bake
        sub.operator("bone_helper.use_bake", text=T("Dùng bake"), icon='ACTION', depress=baked)
        layout.label(text=T("Tóc và váy, frame {start} đến {end}", start=scene.frame_start,
                            end=scene.frame_end), icon='TIME')


# Classes with setting tooltips, registered again when the language changes.
tip_classes = (presets.BONEHELPER_PG_preset, presets.BONEHELPER_PG_bake,
               presets.BONEHELPER_PG_object, BONEHELPER_PG_scene,
               hair.BONEHELPER_OT_hair_add)
classes = (*(c for c in (*presets.classes, *hair.classes, *bake.classes,
                         *skirt.classes)
             if c not in tip_classes),
           BONEHELPER_PT_language, BONEHELPER_PT_hair, BONEHELPER_PT_skirt,
           BONEHELPER_PT_bake)


def register_tips():
    localize(tip_classes)
    for cls in tip_classes:
        bpy.utils.register_class(cls)
    bpy.types.Object.bone_helper = PointerProperty(type=presets.BONEHELPER_PG_object)
    bpy.types.Scene.bone_helper = PointerProperty(type=BONEHELPER_PG_scene)


def unregister_tips():
    del bpy.types.Scene.bone_helper
    del bpy.types.Object.bone_helper
    for cls in reversed(tip_classes):
        bpy.utils.unregister_class(cls)


def relocalize():
    """The stored settings stay in the file; only their definitions are replaced."""
    unregister_tips()
    register_tips()
    arrow.redraw()


def register():
    bpy.utils.register_class(BONEHELPER_AP_preferences)     # holds the language
    register_tips()
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.app.handlers.frame_change_post.append(hair.on_frame)
    bpy.app.handlers.load_post.append(hair.on_load)
    presets.register()
    arrow.register()


def unregister():
    if bpy.app.timers.is_registered(relocalize):
        bpy.app.timers.unregister(relocalize)
    arrow.unregister()
    presets.unregister()
    bpy.app.handlers.load_post.remove(hair.on_load)
    bpy.app.handlers.frame_change_post.remove(hair.on_frame)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    unregister_tips()
    bpy.utils.unregister_class(BONEHELPER_AP_preferences)
