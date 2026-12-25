"""Va chạm đơn giản: mỗi khối là một viên nang (capsule) chạy dọc theo một xương cơ thể,
hoặc một quả cầu (sphere) ở giữa xương đó.

File này chỉ có phần hình học, được hair.solve() gọi cho từng xương tóc ở mỗi bước tính.
Nút bấm, danh sách và phần vẽ khối nằm trong collide_ui.py.
"""
from mathutils import Vector

# Các điểm được kiểm tra trên mỗi xương tóc, tính từ gốc (0) đến ngọn (1).
SAMPLES = (0.25, 0.5, 0.75, 1.0)
# Các kiểu khối: (mã, tên, mô tả, icon, số thứ tự lưu trong file).
SHAPES = (('CAPSULE', "Capsule", "", 'MESH_CAPSULE', 0),
          ('SPHERE', "Sphere", "", 'MESH_UVSPHERE', 1))
PASSES = 12             # số lần đẩy tối đa cho một xương khi nó chạm nhiều khối
SLOPE = 0.5             # xương mọc từ bên trong khối được dẫn ra ngoài với độ dốc này


def closest(a, b, p):
    """Điểm gần `p` nhất trên đoạn thẳng a-b."""
    ab = b - a
    size = ab.length_squared
    if size < 1e-12:
        return a
    return a + ab * min(max((p - a).dot(ab) / size, 0.0), 1.0)


def ends(item, pb, mw):
    """Hai đầu trục của khối trong không gian World. Quả cầu là viên nang có trục dài bằng 0."""
    a, b = mw @ pb.head, mw @ pb.tail
    if item.shape == 'SPHERE':
        a = b = (a + b) / 2
    # `offset` tính theo trục của armature ở dáng gốc, rồi xoay theo xương để khối bám theo.
    turn = pb.matrix @ pb.bone.matrix_local.inverted()
    move = (mw @ turn).to_3x3() @ item.offset
    return a + move, b + move


def capsules(ev, skip=()):
    """[(đầu, đuôi, bán kính)] trong không gian World, theo dáng hiện tại của armature `ev`."""
    bh = ev.bone_helper
    if not bh.collide_on:
        return []
    mw = ev.matrix_world
    out = []
    for item in bh.colliders:
        pb = ev.pose.bones.get(item.name)
        if pb is not None and item.on and item.radius > 0.0 and item.name not in skip:
            out.append((*ends(item, pb, mw), item.radius * mw.median_scale))
    return out


def push(shapes, head, tip):
    """Xoay xương head-tip quanh gốc cho tới khi nằm ngoài các khối.

    Trả về vị trí ngọn mới, hoặc None nếu xương không chạm gì. Độ dài xương giữ nguyên.
    """
    length = (tip - head).length
    near = []
    for a, b, radius in shapes:
        depth = (head - closest(a, b, head)).length
        if depth < radius + length:         # ngoài tầm với của xương thì bỏ qua cho nhanh
            near.append((a, b, radius, depth))
    moved = False
    for _ in range(PASSES if near else 0):
        worst, hit = length * 1e-4, None
        for a, b, radius, start in near:
            for t in SAMPLES:
                p = head.lerp(tip, t)
                away = p - closest(a, b, p)
                # Gốc xương đứng yên. Nếu gốc đã nằm trong khối (tóc mọc từ đầu) thì không thể
                # đòi cả xương ra ngoài ngay: giới hạn tăng dần từ gốc, các đốt sau ra hẳn.
                limit = min(radius, start + SLOPE * t * length)
                need = (limit - away.length) / t
                if need > worst:
                    worst, hit = need, (p, away, limit, b - a)
        if hit is None:
            break
        p, away, limit, along = hit
        missing = limit - away.length
        if away.length < 1e-6:              # nằm đúng trên trục: hướng nào cũng như nhau
            away = along.orthogonal() if along.length > 1e-6 else Vector((0.0, 0.0, 1.0))
        p = p + away.normalized() * missing
        if (p - head).length < 1e-9:
            break
        tip = head + (p - head).normalized() * length
        moved = True
    return tip if moved else None
