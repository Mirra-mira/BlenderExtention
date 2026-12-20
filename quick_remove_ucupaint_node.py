bl_info = {
    "name": "Simple Ucupaint Extention",
    "author": "Assistant",
    "version": (1, 2, 0),
    "blender": (3, 2, 0),  # context.temp_override cần Blender 3.2+
    "location": "View3D / Node Editor > Sidebar (N) > Ucupaint tab",
    "description": "Bake hàng loạt Ucupaint node chưa bake và gỡ Ucupaint node đã bake trên các object đang chọn",
    "category": "Material",
}

import bpy
import os


# ---------- Helpers ----------

def is_ucupaint_node(node):
    # Ucupaint gắn PointerProperty 'yp' cho MỌI NodeTree khi addon được bật,
    # nên hasattr(tree, 'yp') luôn True với cả node group thường.
    # Phải kiểm tra cờ yp.is_ypaint_node (giống cách Ucupaint tự kiểm tra trong common.py).
    if node.type != 'GROUP' or node.node_tree is None:
        return False
    yp = getattr(node.node_tree, 'yp', None)
    return yp is not None and yp.is_ypaint_node


def is_baked(node):
    # Dùng đúng logic của Ucupaint (YRemoveYPaintNode.is_baked trong Root.py):
    # node được coi là đã bake nếu có ít nhất 1 channel có bake target
    # và node ảnh baked của bake target đó còn tồn tại trong tree.
    tree = node.node_tree
    yp = tree.yp
    for ch in yp.channels:
        bt = yp.bake_targets.get(ch.bake_target_name)
        if bt and tree.nodes.get(bt.baked_node):
            return True
    return False


def collect_targets(objects):
    # Trả về list (object, slot_index, material) — mỗi material chỉ lấy 1 lần.
    # Cần giữ lại object + slot_index vì operator của Ucupaint đọc material
    # từ context.object.active_material, nên phải "đứng" đúng object/slot khi gọi.
    seen = set()
    result = []
    for obj in objects:
        # Không phải object nào cũng có material_slots (ví dụ empty, light...) -> bỏ qua.
        if not hasattr(obj, 'material_slots'):
            continue
        for i, slot in enumerate(obj.material_slots):
            mat = slot.material
            if mat is None or not mat.use_nodes:
                continue
            if mat.name in seen:
                continue
            seen.add(mat.name)
            result.append((obj, i, mat))
    return result


def find_base_color_image(mat):
    # Lần theo: Material Output (Surface) <- Principled BSDF (Base Color) <- ?
    #   - Nếu là Image Texture       -> trả về image của nó.
    #   - Nếu là Ucupaint group node -> trả về image baked của channel đang cắm vào Base Color.
    # Không khớp cấu trúc trên -> trả về None (material bị bỏ qua).
    tree = mat.node_tree
    outputs = [n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL']
    if not outputs:
        return None
    # Ưu tiên output đang active (output Blender thực sự dùng để render).
    output = next((n for n in outputs if n.is_active_output), outputs[0])

    surface = output.inputs['Surface']
    if not surface.links:
        return None
    bsdf = surface.links[0].from_node
    if bsdf.type != 'BSDF_PRINCIPLED':
        return None

    base_color = bsdf.inputs['Base Color']
    if not base_color.links:
        return None
    link = base_color.links[0]
    src = link.from_node

    if src.type == 'TEX_IMAGE':
        return src.image

    if is_ucupaint_node(src):
        # Tên output socket của Ucupaint node = tên channel (vd "Color").
        yp = src.node_tree.yp
        ch = yp.channels.get(link.from_socket.name)
        if ch is None:
            return None
        bt = yp.bake_targets.get(ch.bake_target_name)
        if bt is None:
            return None
        baked_node = src.node_tree.nodes.get(bt.baked_node)
        if baked_node is None or baked_node.type != 'TEX_IMAGE':
            return None
        return baked_node.image

    return None


# Ký tự Windows không cho dùng trong tên file.
_INVALID_FILENAME_CHARS = '\\/:*?"<>|'


def rename_image_file(img, new_name):
    # Đổi tên file ảnh trên đĩa thành <new_name>.<đuôi cũ> và cập nhật filepath.
    # Trả về (ok, lý do). Không ghi đè file đã tồn tại.
    if img.packed_file or img.source != 'FILE' or not img.filepath_raw:
        return False, "ảnh packed / chưa lưu ra file"

    old_abs = bpy.path.abspath(img.filepath_raw)
    if not os.path.isfile(old_abs):
        return False, "không tìm thấy file trên đĩa"

    safe_name = ''.join('_' if c in _INVALID_FILENAME_CHARS else c for c in new_name)
    ext = os.path.splitext(old_abs)[1]
    new_abs = os.path.join(os.path.dirname(old_abs), safe_name + ext)

    if os.path.normcase(new_abs) == os.path.normcase(old_abs):
        return True, ""
    if os.path.exists(new_abs):
        return False, f"đã có file '{os.path.basename(new_abs)}'"

    os.rename(old_abs, new_abs)
    # Giữ kiểu đường dẫn tương đối ('//...') nếu trước đó đang là tương đối.
    is_relative = img.filepath_raw.startswith('//')
    # Dùng filepath_raw thay vì filepath: không bắt Blender reload ảnh,
    # tránh mất nét vẽ chưa lưu (image đang dirty).
    img.filepath_raw = bpy.path.relpath(new_abs) if is_relative else new_abs
    return True, ""


def collect_selected_materials(objects):
    # List material duy nhất từ các object đang chọn.
    return [mat for _obj, _i, mat in collect_targets(objects)]


# ---------- Operator ----------

class QUICKREMOVE_OT_ucupaint_node(bpy.types.Operator):
    bl_idname = "object.quick_remove_ucupaint_node"
    bl_label = "Quick Remove Ucupaint Node"
    bl_description = (
        "Duyệt object đang chọn, gỡ Ucupaint node đã bake khỏi material. "
        "Node chưa bake sẽ được giữ lại"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        removed = 0            # số node đã gỡ
        skipped_not_baked = 0  # số node bị bỏ qua vì chưa bake
        checked_mats = 0       # số material đã kiểm

        # Operator gốc của Ucupaint: bật Use Baked + Outside rồi xóa group node,
        # để lại Image + UV Map nối thẳng vào Principled BSDF.
        # Ucupaint đăng ký property 'yp' trên ShaderNodeTree -> không có nghĩa là addon chưa bật.
        if 'yp' not in bpy.types.ShaderNodeTree.bl_rna.properties:
            self.report({'ERROR'}, "Chưa bật addon Ucupaint")
            return {'CANCELLED'}

        targets_list = collect_targets(context.selected_objects)

        if not targets_list:
            self.report({'WARNING'}, "Không có material nào để kiểm (chưa chọn object hoặc object không có material)")
            return {'CANCELLED'}

        for obj, slot_index, mat in targets_list:
            checked_mats += 1
            # Thu thập tên trước rồi mới remove để tránh sửa list đang duyệt.
            node_names = []
            for node in mat.node_tree.nodes:
                if not is_ucupaint_node(node):
                    continue
                if is_baked(node):
                    node_names.append(node.name)
                else:
                    skipped_not_baked += 1

            if not node_names:
                continue

            # Lưu slot đang active để trả lại sau khi xử lý xong.
            prev_slot = obj.active_material_index
            obj.active_material_index = slot_index

            for name in node_names:
                node = mat.node_tree.nodes.get(name)
                if node is None:
                    continue
                # Ucupaint lấy node cần xóa từ node đang active trong material.
                mat.node_tree.nodes.active = node
                # Override context để operator "thấy" object này là object đang active,
                # nhờ vậy xử lý được nhiều object trong 1 lần bấm.
                # 'EXEC_DEFAULT' -> chạy thẳng execute, không bật dialog xác nhận.
                with context.temp_override(object=obj, active_object=obj):
                    result = bpy.ops.wm.y_remove_yp_node('EXEC_DEFAULT')
                if 'FINISHED' in result:
                    removed += 1

            obj.active_material_index = prev_slot

        msg = (
            f"Đã kiểm {checked_mats} material | "
            f"Gỡ {removed} node | "
            f"Bỏ qua (chưa bake): {skipped_not_baked}"
        )
        self.report({'INFO'}, msg)
        return {'FINISHED'}


class QUICKREMOVE_OT_image_name_from_material(bpy.types.Operator):
    bl_idname = "object.quick_image_name_from_material"
    bl_label = "Image Name ← Material"
    bl_description = (
        "Đổi tên image ở Base Color (và tên file ảnh trên đĩa) theo tên material. "
        "Hỗ trợ Image → Principled → Output và Ucupaint (lấy ảnh baked)"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        renamed = 0        # số image đã đổi tên
        skipped = 0        # material không đúng cấu trúc / không có image
        file_failed = []   # image chỉ đổi được tên trong Blender, không đổi được file
        done_images = set()  # tránh đổi 1 image nhiều lần nếu nhiều material dùng chung

        for mat in collect_selected_materials(context.selected_objects):
            img = find_base_color_image(mat)
            if img is None:
                skipped += 1
                continue
            if img.name in done_images:
                continue

            # Đổi file trước (dùng tên material), rồi mới đổi image.name.
            ok, reason = rename_image_file(img, mat.name)
            if not ok:
                file_failed.append(f"{img.name} ({reason})")
            img.name = mat.name
            # Blender có thể thêm hậu tố .001 nếu tên đã bị image khác chiếm.
            done_images.add(img.name)
            renamed += 1

        msg = f"Đổi tên {renamed} image | Bỏ qua: {skipped} material"
        if file_failed:
            msg += f" | Không đổi được file: {', '.join(file_failed)}"
            self.report({'WARNING'}, msg)
        else:
            self.report({'INFO'}, msg)
        return {'FINISHED'}


class QUICKREMOVE_OT_material_name_from_image(bpy.types.Operator):
    bl_idname = "object.quick_material_name_from_image"
    bl_label = "Material Name ← Image"
    bl_description = (
        "Đổi tên material theo tên image ở Base Color. "
        "Hỗ trợ Image → Principled → Output và Ucupaint (lấy ảnh baked)"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        renamed = 0
        skipped = 0

        for mat in collect_selected_materials(context.selected_objects):
            img = find_base_color_image(mat)
            if img is None:
                skipped += 1
                continue
            mat.name = img.name
            renamed += 1

        self.report({'INFO'}, f"Đổi tên {renamed} material | Bỏ qua: {skipped} material")
        return {'FINISHED'}


class QUICKREMOVE_OT_bake_unbaked(bpy.types.Operator):
    bl_idname = "object.simple_ucupaint_bake_unbaked"
    bl_label = "Bake Unbaked Ucupaint"
    bl_description = (
        "Duyệt object đang chọn, bake các Ucupaint node CHƯA bake "
        "(giống bấm nút 'Bake Ucupaint Node' cho từng node). Node đã bake sẽ được bỏ qua"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        if 'yp' not in bpy.types.ShaderNodeTree.bl_rna.properties:
            self.report({'ERROR'}, "Chưa bật addon Ucupaint")
            return {'CANCELLED'}
        if not hasattr(bpy.types, 'WM_OT_y_bake_all_targets'):
            self.report({'ERROR'}, "Bản Ucupaint này không có 'Bake Ucupaint Node' (cần Ucupaint 3.x)")
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            self.report({'ERROR'}, "Hãy chuyển về Object Mode trước khi bake")
            return {'CANCELLED'}

        targets_list = collect_targets(context.selected_objects)
        if not targets_list:
            self.report({'WARNING'}, "Không có material nào để kiểm (chưa chọn object hoặc object không có material)")
            return {'CANCELLED'}

        baked = 0
        skipped_baked = 0
        failed = []

        # Nhớ object active + vùng chọn để trả lại sau khi bake xong.
        view_layer = context.view_layer
        prev_active = view_layer.objects.active
        prev_selected = list(context.selected_objects)

        for obj, slot_index, mat in targets_list:
            if obj.type != 'MESH':
                continue
            node_names = []
            for node in mat.node_tree.nodes:
                if not is_ucupaint_node(node):
                    continue
                if is_baked(node):
                    skipped_baked += 1
                else:
                    node_names.append(node.name)
            if not node_names:
                continue

            prev_slot = obj.active_material_index
            obj.active_material_index = slot_index

            for name in node_names:
                node = mat.node_tree.nodes.get(name)
                if node is None:
                    continue
                # Bake dùng Bake Target Settings sẵn có của node (resolution, UV...),
                # giống hệt bấm nút "Bake Ucupaint Node" trong panel Ucupaint.
                # Ucupaint lấy node cần bake từ node đang active trong material.
                mat.node_tree.nodes.active = node
                # KHÔNG dùng context.temp_override ở đây: khi material dùng chung cho nhiều
                # object, Ucupaint tự nhân bản + gộp mesh rồi đổi object active sang mesh gộp.
                # temp_override sẽ "khóa" object active về obj -> lệnh gộp mesh lỗi
                # ("Active object is not a selected mesh") và bake hỏng.
                # Vì vậy đặt active/selection thật trên view layer rồi gọi bình thường.
                for o in context.selected_objects:
                    o.select_set(False)
                obj.select_set(True)
                view_layer.objects.active = obj
                # Ucupaint nhân bản + gộp mesh tạm khi material dùng chung nhiều object.
                # Nếu bake lỗi giữa chừng, các object tạm đó bị bỏ lại -> trùng mesh trong scene.
                # Ghi nhớ object/mesh có sẵn để dọn object tạm sau khi bake (thành công hay lỗi).
                objs_before = set(bpy.data.objects)
                meshes_before = set(bpy.data.meshes)
                try:
                    # with_prompt mặc định False -> chạy thẳng, không hiện dialog.
                    result = bpy.ops.wm.y_bake_all_targets('EXEC_DEFAULT')
                except RuntimeError as e:
                    # Dòng cuối của lỗi Blender là "Location: ..." -> lấy dòng lỗi thật phía trên.
                    lines = [l for l in str(e).strip().splitlines()
                             if l.strip() and not l.startswith('Location')]
                    failed.append(f"{mat.name} ({lines[-1].strip() if lines else 'lỗi'})")
                    result = set()

                leftovers = [o for o in bpy.data.objects if o not in objs_before]
                leftover_names = [o.name for o in leftovers]
                for o in leftovers:
                    bpy.data.objects.remove(o)
                for me in [m for m in bpy.data.meshes if m not in meshes_before and m.users == 0]:
                    bpy.data.meshes.remove(me)
                if leftover_names:
                    print("[Simple Ucupaint Extention] Dọn object tạm:", leftover_names)

                node = mat.node_tree.nodes.get(name)
                if 'FINISHED' not in result or node is None or not is_baked(node):
                    if not any(f.startswith(mat.name) for f in failed):
                        failed.append(mat.name)
                    continue
                baked += 1

            obj.active_material_index = prev_slot

        # Trả lại vùng chọn và object active như trước khi bấm.
        for o in context.selected_objects:
            o.select_set(False)
        for o in prev_selected:
            if o.name in view_layer.objects:
                o.select_set(True)
        if prev_active is not None and prev_active.name in view_layer.objects:
            view_layer.objects.active = prev_active

        msg = f"Đã bake {baked} node | Bỏ qua (đã bake): {skipped_baked}"
        if failed:
            msg += f" | Lỗi: {', '.join(failed)}"
            self.report({'WARNING'}, msg)
        else:
            self.report({'INFO'}, msg)
        return {'FINISHED'}


# ---------- Use Baked All ----------

def collect_unique_nodes(context):
    # Trả về list (object, slot_index, material, node) của các Ucupaint node.
    # Có chọn object -> chỉ lấy object đang chọn; không chọn gì -> lấy cả view layer.
    # Nhiều material có thể dùng chung 1 node tree -> mỗi tree chỉ lấy 1 lần.
    seen = set()
    result = []
    for obj, i, mat in collect_targets(context.selected_objects or context.view_layer.objects):
        for node in mat.node_tree.nodes:
            if is_ucupaint_node(node) and node.node_tree not in seen:
                seen.add(node.node_tree)
                result.append((obj, i, mat, node))
    return result


class QUICKREMOVE_OT_use_baked_all(bpy.types.Operator):
    bl_idname = "object.simple_ucupaint_use_baked_all"
    bl_label = "Use Baked All"
    bl_description = (
        "Bật/tắt 'Use Baked' cho mọi Ucupaint node của object đang chọn "
        "(không chọn gì = tất cả object). Node chưa bake sẽ không bị bật"
    )
    bl_options = {'REGISTER', 'UNDO'}

    value: bpy.props.BoolProperty(default=True, options={'HIDDEN'})  # True = bật, False = tắt

    def execute(self, context):
        if 'yp' not in bpy.types.ShaderNodeTree.bl_rna.properties:
            self.report({'ERROR'}, "Chưa bật addon Ucupaint")
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            self.report({'ERROR'}, "Hãy chuyển về Object Mode trước")
            return {'CANCELLED'}

        targets = collect_unique_nodes(context)
        if not targets:
            self.report({'WARNING'}, "Không tìm thấy Ucupaint node nào")
            return {'CANCELLED'}

        value = self.value
        changed = 0
        skipped_not_baked = 0  # chưa bake mà bật Use Baked thì material mất hình -> bỏ qua
        for obj, slot_index, mat, node in targets:
            yp = node.node_tree.yp
            if value and not is_baked(node):
                skipped_not_baked += 1
                continue
            if yp.use_baked == value:
                continue
            # Khi đổi use_baked, Ucupaint đọc object/material/node đang active (vd để nối
            # node 'Outside') -> phải "đứng" đúng chỗ, xong thì trả lại như cũ.
            nodes = mat.node_tree.nodes
            prev_slot, prev_node = obj.active_material_index, nodes.active
            obj.active_material_index = slot_index
            nodes.active = node
            with context.temp_override(object=obj, active_object=obj):
                yp.use_baked = value
            nodes.active = prev_node
            obj.active_material_index = prev_slot
            changed += 1

        msg = f"{'Bật' if value else 'Tắt'} Use Baked cho {changed} node"
        if skipped_not_baked:
            msg += f" | Bỏ qua (chưa bake): {skipped_not_baked}"
        self.report({'INFO'}, msg)
        return {'FINISHED'}


def draw_use_baked_all(layout, context):
    # 2 nút bật/tắt + dòng trạng thái (chỉ đếm node đã bake).
    if 'yp' not in bpy.types.ShaderNodeTree.bl_rna.properties:
        return
    row = layout.row(align=True)
    row.operator(QUICKREMOVE_OT_use_baked_all.bl_idname, text="Use Baked All", icon='TEXTURE').value = True
    row.operator(QUICKREMOVE_OT_use_baked_all.bl_idname, text="Tắt Baked All").value = False
    states = [node.node_tree.yp.use_baked for _o, _i, _m, node in collect_unique_nodes(context) if is_baked(node)]
    layout.label(text=f"Use Baked: {sum(states)} bật / {len(states) - sum(states)} tắt")


# ---------- Panels ----------

class QUICKREMOVE_PT_view3d_panel(bpy.types.Panel):
    bl_label = "Simple Ucupaint Extention"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Ucupaint"

    def draw(self, context):
        col = self.layout.column()
        col.operator(QUICKREMOVE_OT_bake_unbaked.bl_idname, icon='RENDER_STILL')
        draw_use_baked_all(col, context)
        col.operator(QUICKREMOVE_OT_ucupaint_node.bl_idname, icon='X')
        col.label(text=f"Đang chọn: {len(context.selected_objects)} object")


class QUICKREMOVE_PT_node_panel(bpy.types.Panel):
    bl_label = "Simple Ucupaint Extention"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "Ucupaint"

    @classmethod
    def poll(cls, context):
        # Chỉ hiện trong shader node editor cho material.
        return context.space_data.tree_type == 'ShaderNodeTree'

    def draw(self, context):
        col = self.layout.column()
        col.operator(QUICKREMOVE_OT_bake_unbaked.bl_idname, icon='RENDER_STILL')
        draw_use_baked_all(col, context)
        col.operator(QUICKREMOVE_OT_ucupaint_node.bl_idname, icon='X')
        col.label(text=f"Đang chọn: {len(context.selected_objects)} object")


# ---------- Context menu (chuột phải trong Object Mode) ----------

def draw_context_menu(self, context):
    # Gắn thêm mục vào cuối menu chuột phải của 3D Viewport ở Object Mode.
    self.layout.separator()
    self.layout.operator(QUICKREMOVE_OT_bake_unbaked.bl_idname, icon='RENDER_STILL')
    self.layout.operator(
        QUICKREMOVE_OT_ucupaint_node.bl_idname,
        text="Quick Remove Ucupaint",
        icon='X',
    )
    self.layout.operator(QUICKREMOVE_OT_image_name_from_material.bl_idname, icon='IMAGE_DATA')
    self.layout.operator(QUICKREMOVE_OT_material_name_from_image.bl_idname, icon='MATERIAL')


# ---------- Register ----------

_classes = (
    QUICKREMOVE_OT_ucupaint_node,
    QUICKREMOVE_OT_image_name_from_material,
    QUICKREMOVE_OT_material_name_from_image,
    QUICKREMOVE_OT_bake_unbaked,
    QUICKREMOVE_OT_use_baked_all,
    QUICKREMOVE_PT_view3d_panel,
    QUICKREMOVE_PT_node_panel,
)


def register():
    for c in _classes:
        bpy.utils.register_class(c)
    # VIEW3D_MT_object_context_menu = menu chuột phải khi đang ở Object Mode.
    bpy.types.VIEW3D_MT_object_context_menu.append(draw_context_menu)


def unregister():
    bpy.types.VIEW3D_MT_object_context_menu.remove(draw_context_menu)
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
