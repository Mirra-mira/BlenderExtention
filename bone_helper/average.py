"""Average Bone: chia đều độ dài các xương đang chọn dọc theo chuỗi, giữ nguyên đường cong.

Chạy trong Edit Mode, từ panel hoặc từ menu chuột phải. Trước đây là addon riêng Average_bone.py.
"""
import bpy

from . import common as C
from .lang import Described, T


def find_chains(selected):
    """Tách các xương đang chọn thành từng chuỗi thẳng, ngắt ở chỗ phân nhánh."""
    def selected_children(bone):
        return [c for c in bone.children if c in selected]

    # Chuỗi bắt đầu ở xương có cha không được chọn, hoặc có cha là chỗ phân nhánh.
    starts = [b for b in selected
              if b.parent not in selected or len(selected_children(b.parent)) > 1]
    chains = []
    for bone in starts:
        chain = [bone]
        while len(kids := selected_children(chain[-1])) == 1:
            chain.append(kids[0])
        chains.append(chain)
    return chains


def resample(chain):
    """Chia đều độ dài các xương trong một chuỗi. Trả về False nếu không có gì để chia."""
    n = len(chain)
    # Đường gấp khúc ban đầu đi qua các khớp xương.
    points = [chain[0].head.copy()] + [b.tail.copy() for b in chain]
    lengths = [(b - a).length for a, b in zip(points, points[1:])]
    total = sum(lengths)
    if n < 2 or total == 0.0:
        return False

    def point_at(distance):
        """Điểm nằm cách gốc `distance`, đo dọc theo đường gấp khúc."""
        for i, length in enumerate(lengths):
            if distance <= length and length > 0.0:
                return points[i].lerp(points[i + 1], distance / length)
            distance -= length
        return points[-1].copy()

    # Giữ đúng điểm gốc và điểm ngọn, chỉ dời các khớp ở giữa. Roll không đổi.
    joints = [points[0], *(point_at(total * k / n) for k in range(1, n)), points[-1]]
    for bone, head, tail in zip(chain, joints, joints[1:]):
        bone.head = head
        bone.tail = tail
    return True


class BONEHELPER_OT_average_length(Described, bpy.types.Operator):
    """Chia đều độ dài các xương đang chọn dọc theo chuỗi, giữ nguyên đường cong ban đầu"""
    bl_idname = "bone_helper.average_length"
    bl_label = "Average Bone Length"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if ob is None or ob.type != 'ARMATURE' or ob.mode != 'EDIT':
            cls.poll_message_set(T("Cần chọn Armature và ở Edit Mode"))
            return False
        return True

    def execute(self, context):
        ob = context.active_object
        # Bỏ qua xương MCH của addon: chúng là con của xương thật nên sẽ bị tính nhầm là nhánh.
        ours = {pb.name for pb in ob.pose.bones if C.is_ours(pb)}
        chains = find_chains({b for b in ob.data.edit_bones if b.select and b.name not in ours})
        done = sum(resample(chain) for chain in chains)
        if not done:
            self.report({'ERROR'}, T("Hãy chọn ít nhất 2 xương nối tiếp nhau"))
            return {'CANCELLED'}
        self.report({'INFO'}, T("Đã chia đều {n} chuỗi xương", n=done))
        return {'FINISHED'}


def draw_menu_item(self, context):
    self.layout.separator()
    self.layout.operator("bone_helper.average_length", text=T("Chia đều độ dài xương"),
                         icon='MOD_LENGTH')


classes = (BONEHELPER_OT_average_length,)


def register():
    bpy.types.VIEW3D_MT_armature_context_menu.append(draw_menu_item)


def unregister():
    bpy.types.VIEW3D_MT_armature_context_menu.remove(draw_menu_item)
