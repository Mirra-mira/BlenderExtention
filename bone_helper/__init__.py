bl_info = {
    "name": "Physics Bone Helper",
    "author": "chinhdatmola",
    "version": (1, 30, 0),
    "blender": (5, 2, 0),
    "location": "View3D > Sidebar (N) > Physics Bone Helper",
    "description": "Hair that lags, loops and reacts to wind; skirts that follow the thighs",
    "category": "Rigging",
}

if "common" in locals():
    import importlib
    lang_ja = importlib.reload(lang_ja)
    lang_ko = importlib.reload(lang_ko)
    lang_zh = importlib.reload(lang_zh)
    lang_zt = importlib.reload(lang_zt)
    lang = importlib.reload(lang)
    common = importlib.reload(common)
    collide = importlib.reload(collide)
    hair = importlib.reload(hair)
    skirt = importlib.reload(skirt)
    arrow = importlib.reload(arrow)
    colours = importlib.reload(colours)
    presets = importlib.reload(presets)
    bake = importlib.reload(bake)
    collide_ui = importlib.reload(collide_ui)
    average = importlib.reload(average)
else:
    from . import arrow, average, bake, collide, collide_ui, colours, common, hair, lang, lang_ja, lang_ko, lang_zh, lang_zt, presets, skirt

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
               ('VI', "Tiếng Việt", "Hiện Physics Bone Helper bằng tiếng Việt"),
               # Thêm vào cuối để lựa chọn đã lưu của người dùng không bị lệch.
               ('JA', "日本語", "Physics Bone Helperを日本語で表示します"),
               ('KO', "한국어", "Physics Bone Helper를 한국어로 표시합니다"),
               ('ZH', "简体中文", "以简体中文显示Physics Bone Helper"),
               ('ZT', "繁體中文", "以繁體中文顯示Physics Bone Helper")])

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


class BONEHELPER_OT_help(bpy.types.Operator):
    """Di chuột vào để đọc mục này làm gì. Bấm vào thì hiện cùng nội dung trong một khung"""
    bl_idname = "bone_helper.help"
    bl_label = "Help"
    bl_options = {'INTERNAL'}

    topic: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        return T(properties.topic or cls.__doc__)

    def execute(self, context):
        lines = T(self.topic).split("\n")

        def draw(menu, context):
            for line in lines:
                menu.layout.label(text=line)
        context.window_manager.popup_menu(draw, title="Physics Bone Helper", icon='QUESTION')
        return {'FINISHED'}


# Thứ tự các mục theo bl_order. Blender nhớ vị trí từng mục trong file theo bl_idname, nên khi đổi
# thứ tự mặc định phải đổi cả số trong bl_idname, nếu không file cũ vẫn giữ thứ tự cũ.
class BonePanel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Physics Bone Helper"
    help_text = ""

    def draw_header_preset(self, context):
        # Dấu ? ở góc phải tiêu đề, vẫn thấy khi mục đang thu gọn.
        self.layout.operator("bone_helper.help", text="", icon='QUESTION',
                             emboss=False).topic = self.help_text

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
    bl_label = ""
    bl_order = 0
    help_text = "Chọn ngôn ngữ cho nút, chú thích và thông báo của addon"

    def draw_header(self, context):
        self.layout.label(text=T("Ngôn ngữ"))

    def draw(self, context):
        prefs = context.preferences.addons[__package__].preferences
        # Danh sách thả xuống: năm nút trên một hàng sẽ bị cắt chữ.
        self.layout.prop(prefs, "language", text="", icon='WORLD')


class BONEHELPER_PT_hair(BonePanel, bpy.types.Panel):
    bl_idname = "BONEHELPER_PT_1_hair"
    bl_label = ""
    bl_order = 1
    help_text = ("Làm tóc, hoặc dải váy, đung đưa theo chuyển động, theo gió hoặc lặp vòng (Loop).\n"
                 "Chọn xương gốc của từng chuỗi rồi bấm Thêm Vật lý, sau đó chỉnh bằng preset")

    def draw_header(self, context):
        self.layout.label(text=T("Vật lý"))

    def draw(self, context):
        ob = self.ready(context)
        if ob is None:
            return
        layout = self.layout
        # Khi dùng bản bake, mọi ô chỉnh tóc khoá lại vì chúng không có tác dụng lên keyframe.
        baked = hair.current_bake(ob) is not None
        if baked:
            layout.label(text=T("Tắt Dùng bake để chỉnh"), icon='INFO')
        root, layout = layout, layout.column()
        layout.enabled = not baked
        layout.operator("bone_helper.hair_add", text=T("Thêm Vật lý"), icon='CON_TRACKTO')
        chains = hair.get_chains(ob)
        if chains:
            self.draw_chains(layout, ob.bone_helper, chains)
            self.draw_strands(root, ob.bone_helper, chains, not baked)
        else:
            layout.label(text=T("Chọn xương gốc rồi bấm nút"), icon='INFO')
        self.draw_presets(root, ob.bone_helper, chains, not baked)
        preset = presets.active(ob.bone_helper)
        if preset is not None:
            self.draw_settings(context, root, ob.bone_helper, preset, not baked)
            self.draw_wind(root, ob.bone_helper, preset, not baked)

    def draw_chains(self, layout, bh, chains):
        on = any(hair.is_on(ls) for ls in chains.values())
        row = layout.row(align=True)
        row.operator("bone_helper.hair_toggle", text=T("Bật / Tắt"),
                     icon='HIDE_OFF' if on else 'HIDE_ON')
        row.operator("bone_helper.hair_reset", text=T("Reset"), icon='LOOP_BACK')
        row.operator("bone_helper.hair_remove", text=T("Gỡ bỏ"), icon='TRASH')
        layout.operator("bone_helper.hair_reset", text=T("Reset All"),
                        icon='FILE_REFRESH').every = True

    def draw_strands(self, root, bh, chains, enabled):
        # Phần thu gọn có sẵn của Blender: bấm vào tiêu đề để đóng/mở, Blender tự nhớ trạng thái.
        # Nó chỉ dùng được ở layout gốc của panel nên không đặt trong column.
        header, body = root.panel("bone_helper_strands")
        picked = [ls for ls in chains.values() if hair.is_selected(ls)]
        if picked:
            # Xương active quyết định preset đang chỉnh, nên ưu tiên hiện tên lọn của nó.
            active = self.active_links(picked)
            text = T("Đang chọn: {name}", name=active[0].pb.name)
            if len(picked) > 1:
                text = T("Đang chọn: {name} và {n} chuỗi khác", name=active[0].pb.name,
                         n=len(picked) - 1)
            header.label(text=text, icon='BONE_DATA')
        else:
            header.label(text=T("Chưa chọn xương nào"), icon='BONE_DATA')
        if body is None:        # đang thu gọn
            return
        body.enabled = enabled
        col = body.box().column(align=True)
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

    def draw_presets(self, root, bh, chains, enabled):
        header, layout = root.panel("bone_helper_presets")
        header.label(text=T("Preset"), icon='PRESET')
        if layout is None:      # đang thu gọn
            return
        layout.enabled = enabled
        usage = {}
        if bh.presets:
            for links in chains.values():
                uid = hair.settings_of(bh, links).uid
                usage[uid] = usage.get(uid, 0) + 1
        presets.BONEHELPER_UL_presets.usage = usage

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
        if bh.presets:
            layout.operator("bone_helper.preset_assign_selected",
                            text=T("Gán cho xương đang chọn"), icon='CHECKMARK')

    def draw_settings(self, context, root, bh, s, enabled):
        """Phần chỉnh xương: mọi ô ở đây thuộc preset đang chọn."""
        header, layout = root.panel("bone_helper_settings")
        header.label(text=T("Chỉnh xương: {name}", name=s.name), icon='OPTIONS')
        if layout is None:      # đang thu gọn
            return
        layout.enabled = enabled
        prop(layout, s, "loop", icon='FILE_REFRESH', toggle=True)
        col = layout.column(align=True)
        if s.loop:
            for name in ("loop_angle", "loop_x", "loop_y", "loop_cycles", "loop_delay",
                         "loop_variation"):
                prop(col, s, name)
            scene = context.scene
            length = scene.frame_end - scene.frame_start + 1
            seconds = length * scene.render.fps_base / scene.render.fps / s.loop_cycles
            row = layout.row()
            row.label(text=T("Vòng {frames} frame, mỗi nhịp {seconds:.1f} giây",
                             frames=length, seconds=seconds), icon='TIME')
            # Dấu ? giải thích cách đổi tốc độ nhịp.
            row.operator("bone_helper.help", text="", icon='QUESTION', emboss=False).topic = (
                "Độ dài vòng lặp lấy từ Start đến End của timeline. Mỗi nhịp dài bằng vòng lặp chia cho Số nhịp.\nTăng Số nhịp ở trên thì tóc đung đưa nhanh hơn, giảm thì chậm hơn")
        else:
            for name in ("hair_stiffness", "hair_damping", "hair_gravity"):
                prop(col, s, name)
            layout.label(text=T("Bấm Play (Space) để thấy độ trễ"), icon='PLAY')
        # Hai ô này dùng cho cả Loop lẫn lò xo.
        col = layout.column(align=True)
        for name in ("hair_strength", "hair_root"):
            prop(col, s, name)

    def draw_wind(self, root, bh, s, enabled):
        """Phần gió của preset đang chọn. Nút Gió chung quyết định nó dùng gió nào."""
        header, layout = root.panel("bone_helper_wind")
        header.label(text=f"{T('Gió')}: {s.name}", icon='FORCE_WIND')
        if layout is None:      # đang thu gọn
            return
        layout.enabled = enabled
        row = layout.row(align=True)
        prop(row, s, "wind_shared", toggle=True, icon='FORCE_WIND')
        prop(row, bh, "wind_arrow", toggle=True,
             icon='HIDE_OFF' if bh.wind_arrow else 'HIDE_ON')
        # Cùng ba ô, nhưng thuộc gió chung của rig hoặc gió riêng của preset.
        col = layout.column(align=True)
        source = bh if s.wind_shared else s
        for name in ("wind_strength" if s.wind_shared else "wind_angle", "wind_direction",
                     "wind_lift"):
            prop(col, source, name)


class BONEHELPER_PT_skirt(BonePanel, bpy.types.Panel):
    bl_idname = "BONEHELPER_PT_2_skirt"
    bl_label = ""
    bl_order = 2
    help_text = ("Làm váy xoay theo đùi để chân nhấc lên ít bị xuyên.\n"
                 "Chọn xương đùi trái, đùi phải, hông, rồi chọn các xương váy và bấm Tạo MCH Skirt Rotation")

    def draw_header(self, context):
        self.layout.label(text=T("MCH Váy"))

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
        prop(col, picks, "rig")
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
    bl_idname = "BONEHELPER_PT_5_bake"
    bl_label = ""
    bl_order = 5
    help_text = ("Ghi chuyển động tóc và váy thành keyframe để xuất sang Unity.\n"
                 "Action gốc không bị sửa. Tắt Dùng bake để quay về chỉnh tiếp, rồi Bake lại.\nBake xong và thấy ưng thì nhớ đổi tên để lưu lại kết quả. Lần bake sau sẽ tạo bản mới")

    def draw_header(self, context):
        self.layout.label(text=T("Bake"))

    def draw(self, context):
        ob = self.ready(context)
        if ob is None:
            return
        layout = self.layout
        scene = context.scene
        current = hair.current_bake(ob)
        baked = current is not None
        bakes = bake.existing(ob)
        replaced = bake.target(ob)[1]
        if bakes:       # bản đang dùng, hoặc bản mà nút Dùng bake sẽ mở
            chosen = current or bakes[-1]
            row = layout.row(align=True)
            row.prop(chosen.action, "name", text=T("Tên"))
            if len(bakes) > 1:
                row.menu("BONEHELPER_MT_bakes", text="", icon='DOWNARROW_HLT')
            if chosen == replaced:      # vẫn mang tên mặc định nên lần bake sau sẽ thay nó
                layout.label(text=T("Đổi tên để lưu lại kết quả này"), icon='INFO')
        sub = layout.row(align=True)
        sub.enabled = not baked
        sub.operator("bone_helper.bake", icon='REC', text=T("Bake"))
        sub.operator("bone_helper.bake", text=T("Bake All")).everything = True
        sub = layout.row()
        sub.enabled = bool(bakes)
        sub.operator("bone_helper.use_bake", text=T("Dùng bake"), icon='ACTION', depress=baked)
        row = layout.row()
        row.enabled = not baked
        prop(row, ob.bone_helper, "bake_cyclic")
        layout.label(text=T("Tóc và váy, frame {start} đến {end}", start=scene.frame_start,
                            end=scene.frame_end), icon='TIME')


class BONEHELPER_PT_colours(BonePanel, bpy.types.Panel):
    bl_idname = "BONEHELPER_PT_4_colours"
    bl_label = ""
    bl_order = 4
    help_text = ("Màu cho biết mỗi xương đang được gắn gì: đung đưa, theo đùi/hông, hoặc cả hai.\n"
                 "Bấm vào ô màu để đổi màu")

    def draw_header(self, context):
        self.layout.label(text=T("Màu xương"))

    def draw(self, context):
        ob = self.ready(context)
        if ob is None:
            return
        bh = ob.bone_helper
        prop(self.layout, bh, "colour_on", toggle=True, icon='COLOR')
        # Ba ô màu vừa là chú thích, vừa bấm vào để đổi màu.
        col = self.layout.column(align=True)
        col.active = bh.colour_on
        for name in ("colour_swing", "colour_follow", "colour_both"):
            split = col.split(factor=0.25, align=True)
            split.prop(bh, name, text="")
            split.label(text=T(bh.bl_rna.properties[name].name))


class BONEHELPER_PT_collide(BonePanel, bpy.types.Panel):
    bl_idname = "BONEHELPER_PT_3_collide"
    bl_label = ""
    bl_order = 3
    help_text = ("Đẩy tóc và váy ra ngoài cơ thể để bớt xuyên.\n"
                 "Chọn xương đùi, hông, ngực... rồi bấm Thêm xương đang chọn và chọn Capsule (tay, chân, thân) hoặc Sphere (đầu, hông), sau đó chỉnh Bán kính cho vừa cơ thể")

    def draw_header(self, context):
        self.layout.label(text=T("Va chạm"))

    def draw(self, context):
        ob = self.ready(context)
        if ob is None:
            return
        layout = self.layout
        bh = ob.bone_helper
        if hair.current_bake(ob) is not None:
            layout.label(text=T("Tắt Dùng bake để chỉnh"), icon='INFO')
            layout = layout.column()
            layout.enabled = False
        layout.menu("BONEHELPER_MT_collider_add", text=T("Thêm xương đang chọn"), icon='ADD')
        if not bh.colliders:
            layout.label(text=T("Chọn xương đùi, hông, ngực..."), icon='INFO')
            return
        row = layout.row(align=True)
        prop(row, bh, "collide_on", toggle=True, icon='MOD_PHYSICS')
        sub = row.row(align=True)
        sub.active = bh.collide_on
        prop(sub, bh, "collide_show", toggle=True,
             icon='HIDE_OFF' if bh.collide_show else 'HIDE_ON')
        row = layout.row()
        row.active = bh.collide_on
        row.template_list("BONEHELPER_UL_colliders", "", bh, "colliders", bh, "collider_index",
                          rows=3)
        row.operator("bone_helper.collider_remove", text="", icon='REMOVE')
        # Kiểu, bán kính và vị trí của khối đang chọn (nét đậm trên viewport).
        if 0 <= bh.collider_index < len(bh.colliders):
            col = layout.column()
            col.active = bh.collide_on
            item = bh.colliders[bh.collider_index]
            collide_ui.draw_shape(col, item)
            prop(col, item, "radius")
            prop(col, item, "offset")
        if collide_ui.skirt_without_hair(ob):
            layout.label(text=T("Váy cần Thêm Vật lý để va chạm"), icon='INFO')


class BONEHELPER_PT_average(BonePanel, bpy.types.Panel):
    bl_idname = "BONEHELPER_PT_6_average"
    bl_label = ""
    bl_order = 6
    help_text = ("Chia đều độ dài các xương trong một chuỗi mà vẫn giữ đường cong. Nên làm trước khi Bake.\n"
                 "Vào Edit Mode, chọn các xương nối tiếp nhau (chọn nhiều chuỗi cùng lúc cũng được) rồi bấm nút. Nút này cũng có trong menu chuột phải")

    def draw_header(self, context):
        self.layout.label(text="Average Bone")

    def draw(self, context):
        # Mục duy nhất chạy trong Edit Mode, nên không dùng ready().
        ob = context.active_object
        if ob is None or ob.type != 'ARMATURE':
            self.layout.label(text=T("Hãy chọn một Armature"), icon='INFO')
        elif ob.mode != 'EDIT':
            self.layout.label(text=T("Hãy vào Edit Mode"), icon='INFO')
        else:
            self.layout.operator("bone_helper.average_length", text=T("Chia đều độ dài xương"),
                                 icon='MOD_LENGTH')


# Classes with setting tooltips, registered again when the language changes.
tip_classes = (presets.BONEHELPER_PG_preset, presets.BONEHELPER_PG_bake,
               presets.BONEHELPER_PG_collider, presets.BONEHELPER_PG_object, BONEHELPER_PG_scene,
               hair.BONEHELPER_OT_hair_add)
classes = (*(c for c in (*presets.classes, *hair.classes, *bake.classes,
                         *skirt.classes, *collide_ui.classes, *average.classes)
             if c not in tip_classes),
           BONEHELPER_OT_help, BONEHELPER_PT_language, BONEHELPER_PT_hair, BONEHELPER_PT_skirt,
           BONEHELPER_PT_bake, BONEHELPER_PT_colours, BONEHELPER_PT_collide,
           BONEHELPER_PT_average)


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
    collide_ui.register()
    average.register()


def unregister():
    if bpy.app.timers.is_registered(relocalize):
        bpy.app.timers.unregister(relocalize)
    average.unregister()
    collide_ui.unregister()
    arrow.unregister()
    presets.unregister()
    bpy.app.handlers.load_post.remove(hair.on_load)
    bpy.app.handlers.frame_change_post.remove(hair.on_frame)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    unregister_tips()
    bpy.utils.unregister_class(BONEHELPER_AP_preferences)
