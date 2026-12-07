bl_info = {
    "name": "Quick Remove Ucupaint Node",
    "author": "Assistant",
    "version": (1, 0, 0),
    "blender": (3, 0, 0),
    "location": "View3D / Node Editor > Sidebar (N) > Ucupaint tab",
    "description": "Quét các object đang chọn, tìm Ucupaint node đã bake và gỡ khỏi material",
    "category": "Material",
}

import bpy


# ---------- Helpers ----------

def is_ucupaint_node(node):
    # Ucupaint đánh dấu tree của nó bằng property 'yp' (PropertyGroup do addon đăng ký).
    # Nếu Ucupaint chưa cài -> hasattr trả về False -> node bị coi là node group thường.
    if node.type != 'GROUP' or node.node_tree is None:
        return False
    return hasattr(node.node_tree, 'yp')


def is_baked(node):
    # Heuristic: bên trong tree có TEX_IMAGE tên bắt đầu 'Baked' và đã gán image -> coi như đã bake.
    tree = node.node_tree
    for n in tree.nodes:
        if n.type == 'TEX_IMAGE' and n.name.startswith('Baked') and n.image is not None:
            return True
    return False


def collect_target_materials(objects):
    # Trả về list các material duy nhất từ các object (bỏ trùng, bỏ material rỗng / không dùng nodes).
    seen = set()
    result = []
    for obj in objects:
        # Không phải object nào cũng có material_slots (ví dụ empty, light...) -> bỏ qua.
        if not hasattr(obj, 'material_slots'):
            continue
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or not mat.use_nodes:
                continue
            if mat.name in seen:
                continue
            seen.add(mat.name)
            result.append(mat)
    return result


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

        materials = collect_target_materials(context.selected_objects)

        if not materials:
            self.report({'WARNING'}, "Không có material nào để kiểm (chưa chọn object hoặc object không có material)")
            return {'CANCELLED'}

        for mat in materials:
            checked_mats += 1
            # Thu thập trước rồi mới remove để tránh sửa list đang duyệt.
            targets = []
            for node in mat.node_tree.nodes:
                if not is_ucupaint_node(node):
                    continue
                if is_baked(node):
                    targets.append(node)
                else:
                    skipped_not_baked += 1

            for node in targets:
                tree = node.node_tree
                mat.node_tree.nodes.remove(node)
                # Nếu tree không còn ai dùng -> xóa luôn data-block để tránh rác.
                if tree is not None and tree.users == 0:
                    try:
                        bpy.data.node_groups.remove(tree)
                    except Exception as e:
                        # Không chặn flow chính; chỉ log ra console.
                        print(f"[Quick Remove Ucupaint] Không xóa được tree '{tree.name}': {e}")
                removed += 1

        msg = (
            f"Đã kiểm {checked_mats} material | "
            f"Gỡ {removed} node | "
            f"Bỏ qua (chưa bake): {skipped_not_baked}"
        )
        self.report({'INFO'}, msg)
        return {'FINISHED'}


# ---------- Panels ----------

class QUICKREMOVE_PT_view3d_panel(bpy.types.Panel):
    bl_label = "Quick Remove Ucupaint"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Ucupaint"

    def draw(self, context):
        col = self.layout.column()
        col.operator(QUICKREMOVE_OT_ucupaint_node.bl_idname, icon='X')
        col.label(text=f"Đang chọn: {len(context.selected_objects)} object")


class QUICKREMOVE_PT_node_panel(bpy.types.Panel):
    bl_label = "Quick Remove Ucupaint"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "Ucupaint"

    @classmethod
    def poll(cls, context):
        # Chỉ hiện trong shader node editor cho material.
        return context.space_data.tree_type == 'ShaderNodeTree'

    def draw(self, context):
        col = self.layout.column()
        col.operator(QUICKREMOVE_OT_ucupaint_node.bl_idname, icon='X')
        col.label(text=f"Đang chọn: {len(context.selected_objects)} object")


# ---------- Register ----------

_classes = (
    QUICKREMOVE_OT_ucupaint_node,
    QUICKREMOVE_PT_view3d_panel,
    QUICKREMOVE_PT_node_panel,
)


def register():
    for c in _classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
