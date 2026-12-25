"""Tô màu xương theo phần được gắn, để không lẫn với màu xanh lá mặc định của constraint.

Màu nằm ở Pose Bone, nên màu sẵn có của rig (đặt ở Bone) không bị đụng tới và tự hiện lại
khi gỡ. Xương nào người dùng đã tự đặt màu ở Pose thì bỏ qua.
"""
from . import hair, skirt

PAINTED = "bh_colour"       # đánh dấu trên pose bone: màu này do addon tô


def wanted(ob):
    """{tên xương: màu} của mọi xương đang được addon gắn."""
    bh = ob.bone_helper
    if not bh.colour_on:
        return {}
    swing = {l.pb.name for links in hair.get_chains(ob).values() for l in links}
    follow = {pb.name for pb, _ in skirt.our_constraints(ob)}
    out = {name: bh.colour_swing for name in swing - follow}
    out.update({name: bh.colour_follow for name in follow - swing})
    out.update({name: bh.colour_both for name in swing & follow})
    return out


def paint(ob):
    """Tô các xương đang gắn, trả màu cho các xương không còn gắn."""
    colours = wanted(ob)
    for pb in ob.pose.bones:
        ours = PAINTED in pb
        if pb.name in colours and (ours or pb.color.palette == 'DEFAULT'):
            base = colours[pb.name]
            pb[PAINTED] = True
            pb.color.palette = 'CUSTOM'
            custom = pb.color.custom
            custom.normal = base
            # Xương đang chọn và đang active sáng dần lên, vẫn nhận ra màu gốc.
            custom.select = [c + (1.0 - c) * 0.45 for c in base]
            custom.active = [c + (1.0 - c) * 0.75 for c in base]
            custom.show_colored_constraints = False     # không cho Blender phủ màu xanh lá lên
        elif ours:
            pb.color.palette = 'DEFAULT'
            del pb[PAINTED]
