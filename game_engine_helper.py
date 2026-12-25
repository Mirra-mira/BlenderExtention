bl_info = {
    "name": "Game Engine Helper",
    "author": "Assistant",
    "version": (2, 2, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar (N) > GE Helper",
    "description": (
        "Chuẩn bị scene cho Unity/game engine: gộp material Image/Ucupaint baked thành "
        "atlas Power of 2, mark 2 mặt, kiểm tra texture lặp, gán mat cho obj thiếu mat, "
        "phân loại Static / Dynamic / Prefab, apply modifier nhân vật giữ shape key và xuất FBX"
    ),
    "category": "Material",
}

# =============================================================================
# TỔNG QUAN
# -----------------------------------------------------------------------------
# 1. Phân tích material của các object đang chọn:
#      Material Output (Surface) <- Principled BSDF
#      - Base Color: BẮT BUỘC là ảnh (Image Texture hoặc Ucupaint đã bake),
#                    nếu không -> material bị bỏ qua (giữ nguyên trên object).
#      - Alpha / Metallic / Roughness: ảnh hoặc giá trị hằng trên socket.
#      - Normal: Normal Map node <- Image Texture, hoặc Ucupaint baked; không có -> phẳng.
#      - Material có texture LẶP (UV trải qua hơn 1 ô, hoặc node Mapping khác mặc định)
#        không nằm được trong atlas -> bị bỏ qua, trừ khi bật "Ép gộp" trên panel.
# 2. Mỗi nhóm material có cùng nguồn ảnh = 1 ô trong atlas, kích thước = ảnh Base Color.
#    Padding nằm BÊN TRONG ô (ảnh thu nhỏ lại một chút + kéo dài mép) để tổng thể
#    vẫn xếp khít kiểu Power of 2.
# 3. Xếp ô vào atlas Power of 2 nhỏ nhất vừa đủ, ghép pixel bằng numpy (không cần Pillow).
# 4. Lưu PNG theo tên người dùng chọn (trùng thì ghi đè), tạo material cùng tên,
#    chuyển UV vào vùng ô tương ứng, gộp các slot dùng material atlas thành 1 slot.
# 5. (Nút riêng) Đổi thư mục của mọi Collection Exporter FBX trong file sang thư mục xuất,
#    để trống thì dùng thư mục atlas. Chỉ đổi đường dẫn, không tự xuất.
# 6. Phân loại Static / Dynamic / Prefab (obj["geh_role"]) + chuyển vào collection cùng tên,
#    rồi xuất FBX: Static 1 file, Dynamic 1 file, mỗi Prefab 1 file (origin giữa đáy).
# 7. Nhân vật: quét modifier đang bật trên các object đang chọn (lấy body làm chuẩn), chọn
#    Giữ / Bỏ từng modifier, rồi apply những cái được giữ mà vẫn còn shape key.
#    Export tích "Là nhân vật": xuất rig + mesh + animation ra '<tên>.fbx', không có đuôi.
# Tên file cũ (tới 2.1.0) là game_engine_material_combiner.py. idname và property vẫn là gemc.* / geh_*
# để file .blend cũ không mất thiết lập.
# =============================================================================

import os

import bpy
import numpy as np
from bpy.props import (
    BoolProperty, CollectionProperty, EnumProperty, IntProperty, PointerProperty, StringProperty,
)

# Hệ số độ sáng Rec.709 — dùng khi cắm ảnh màu vào socket giá trị (vd Color -> Roughness).
# Đánh dấu 2 mặt (custom property) — bền vững qua Combine:
#   - Material "<tên>_TwoSided" hoặc material có property "two_sided" = material 2 mặt.
#   - Khi Combine, object dùng material 2 mặt được gắn obj["two_sided"] = True
#     (vì sau Combine mọi slot đều thành material atlas, mất dấu 2 mặt).
#   - Material atlas do Combine tạo có property "gemc_atlas" để nút Tách nhận ra.
TWO_SIDED_PROP = "two_sided"
TWO_SIDED_SUFFIX = "_TwoSided"
ATLAS_PROP = "gemc_atlas"

LUMINANCE = np.array((0.2126, 0.7152, 0.0722), dtype=np.float32)
FLAT_NORMAL = (0.5, 0.5, 1.0)  # normal map "phẳng" (không làm lệch bề mặt)
UV_EPS = 0.001  # sai số UV: chạm mép 0 hoặc 1 không bị tính là vượt khoảng

# (key, tên socket trên Principled BSDF, loại dữ liệu)
#   color  = 3 kênh RGB, value = 1 kênh, normal = 3 kênh normal map
MAPS = (
    ("base", "Base Color", "color"),
    ("alpha", "Alpha", "value"),
    ("metallic", "Metallic", "value"),
    ("roughness", "Roughness", "value"),
    ("normal", "Normal", "normal"),
)
MAP_CHANNELS = {"color": 3, "value": 1, "normal": 3}

# Nguồn dữ liệu của 1 map được biểu diễn bằng tuple (hash được, để gom nhóm):
#   ("const", (giá trị, ...))                      -> màu/giá trị hằng
#   ("image", tên_image, ((kênh_ảnh, invert), ...)) -> lấy các kênh của 1 ảnh


# ---------- Đọc node tree ----------

def _incoming_link(socket):
    # Link đang cắm vào socket, bỏ qua Reroute; link bị mute/hỏng coi như không có.
    while socket.is_linked:
        link = socket.links[0]
        if not link.is_valid or link.is_muted:
            return None
        if link.from_node.type == 'REROUTE':
            socket = link.from_node.inputs[0]
            continue
        return link
    return None


def _is_ucupaint_node(node):
    # Ucupaint gắn 'yp' cho mọi ShaderNodeTree; is_ypaint_node mới phân biệt được.
    tree = getattr(node, "node_tree", None)
    yp = getattr(tree, "yp", None) if tree else None
    return bool(yp and yp.is_ypaint_node)


def _ucupaint_source(link):
    # Ảnh baked của channel Ucupaint đang cắm qua link.
    # Bake target có thể đóng gói nhiều channel vào R/G/B/A của 1 ảnh:
    #   bt.r/g/b/a.channel_name    = channel nào nằm ở kênh ảnh đó
    #   bt.r/g/b/a.subchannel_index = kênh con của channel (0..2 với channel RGB)
    #   bt.r/g/b/a.invert_value     = có đảo giá trị không
    # (cùng logic với get_bake_target_subchannel_ids_* trong common.py của Ucupaint)
    tree = link.from_node.node_tree
    yp = tree.yp
    ch = yp.channels.get(link.from_socket.name)
    if ch is None:
        return None, "không tìm thấy channel Ucupaint '{}'".format(link.from_socket.name)

    bt = yp.bake_targets.get(ch.bake_target_name)
    node = tree.nodes.get(bt.baked_node) if bt else None
    if node is None or node.type != 'TEX_IMAGE' or node.image is None:
        return None, "channel Ucupaint '{}' chưa bake".format(ch.name)

    subs = (bt.r, bt.g, bt.b, bt.a)
    if ch.type == 'VALUE':
        for i, sub in enumerate(subs):
            if sub.channel_name == ch.name:
                return ("image", node.image.name, ((i, sub.invert_value),)), None
        return None, "không đọc được bake target của '{}'".format(ch.name)

    # Channel RGB / NORMAL: tìm kênh ảnh chứa từng kênh con 0, 1, 2.
    comps = []
    for j in range(3):
        found = next(
            ((i, sub.invert_value) for i, sub in enumerate(subs)
             if sub.channel_name == ch.name and sub.subchannel_index == str(j)),
            None,
        )
        if found is None:
            return None, "không đọc được bake target của '{}'".format(ch.name)
        comps.append(found)
    return ("image", node.image.name, tuple(comps)), None


def _const_source(socket, kind):
    if kind == "normal":
        return ("const", FLAT_NORMAL)
    value = socket.default_value
    if kind == "color":
        return ("const", tuple(value)[:3])
    return ("const", (float(value),))


def _resolve_socket(socket, kind):
    # Trả về (nguồn, lỗi). nguồn=None nghĩa là cấu trúc node không hỗ trợ.
    link = _incoming_link(socket)
    if link is None:
        return _const_source(socket, kind), None

    node = link.from_node
    if kind == "normal" and node.type == 'NORMAL_MAP':
        # Normal Map node: lấy ảnh cắm vào ô Color của nó.
        link = _incoming_link(node.inputs["Color"])
        if link is None:
            return _const_source(socket, kind), None
        node = link.from_node

    if node.type == 'TEX_IMAGE' and node.image is not None:
        if link.from_socket.name == "Alpha":
            return ("image", node.image.name, ((3, False),)), None
        return ("image", node.image.name, ((0, False), (1, False), (2, False))), None

    if _is_ucupaint_node(node):
        return _ucupaint_source(link)

    return None, "'{}' nối từ node '{}' (không hỗ trợ)".format(socket.name, node.name)


def _mapping_note(socket):
    """Mô tả node Mapping khác mặc định đứng trước ảnh cắm vào socket, None nếu không có.

    Atlas chỉ chuyển UV của mesh, không tính node Mapping -> gộp vào sẽ sai hình.
    """
    link = _incoming_link(socket)
    if link and link.from_node.type == 'NORMAL_MAP':
        link = _incoming_link(link.from_node.inputs["Color"])
    if link is None or link.from_node.type != 'TEX_IMAGE':
        return None
    link = _incoming_link(link.from_node.inputs["Vector"])
    if link is None or link.from_node.type != 'MAPPING' or link.from_node.mute:
        return None

    for inp in link.from_node.inputs:
        if inp.name == "Vector" or not inp.enabled:
            continue
        if inp.is_linked:
            return "Mapping {} nối node".format(inp.name)
        # Ảnh là 2D nên trục Z của Location / Scale không có tác dụng.
        values = tuple(inp.default_value) if inp.name == "Rotation" else tuple(inp.default_value)[:2]
        default = 1.0 if inp.name == "Scale" else 0.0
        if any(abs(v - default) > 1e-4 for v in values):
            return "Mapping {} {}".format(inp.name, " x ".join("{:.3g}".format(v) for v in values))
    return None


def analyze_material(mat):
    """Trả về (sources, lý_do_bỏ_qua, cảnh_báo).

    sources: dict key map -> nguồn, hoặc None nếu material không hợp lệ.
             Thêm sources["mapping"] = mô tả node Mapping khác mặc định (hoặc None).
    """
    tree = mat.node_tree if mat else None
    if tree is None:
        return None, "không dùng node", []

    outputs = [n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL']
    if not outputs:
        return None, "không có Material Output", []
    # Ưu tiên output đang active (cái Blender thực sự dùng).
    output = next((n for n in outputs if n.is_active_output), outputs[0])

    link = _incoming_link(output.inputs["Surface"])
    if link is None or link.from_node.type != 'BSDF_PRINCIPLED':
        return None, "Surface không nối từ Principled BSDF", []
    bsdf = link.from_node

    sources = {"mapping": None}
    warnings = []
    for key, socket_name, kind in MAPS:
        socket = bsdf.inputs[socket_name]
        src, err = _resolve_socket(socket, kind)
        if key == "base":
            if src is None or src[0] != "image":
                return None, err or "Base Color không phải ảnh", []
        elif src is None:
            # Map phụ không đọc được -> dùng giá trị hằng trên socket, kèm cảnh báo.
            warnings.append("{}: {}".format(mat.name, err))
            src = _const_source(socket, kind)
        sources[key] = src
        sources["mapping"] = sources["mapping"] or _mapping_note(socket)
    return sources, None, warnings


def is_two_sided_material(mat):
    return bool(mat) and (mat.get(TWO_SIDED_PROP) or mat.name.endswith(TWO_SIDED_SUFFIX))


def selected_mesh_objects(context):
    return [o for o in context.selected_objects if o.type == 'MESH']


def collect_materials(objects):
    # Material duy nhất trên các object (theo thứ tự xuất hiện), bỏ slot rỗng.
    seen = {}
    for obj in objects:
        for slot in obj.material_slots:
            if slot.material and slot.material.name not in seen:
                seen[slot.material.name] = slot.material
    return list(seen.values())


# ---------- Nhận ra texture lặp ----------

def _loop_islands(mesh, uvs, loop_total):
    """Số hiệu UV island của từng loop.

    Hai mặt cùng island khi chung đỉnh VÀ chung UV tại đỉnh đó. Không dùng
    bpy_extras.mesh_linked_uv_islands vì hàm đó chỉ so UV: 2 mảnh rời nhau tình cờ
    chạm cùng 1 góc UV cũng bị gộp làm một -> báo lặp nhầm.
    """
    verts = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", verts)
    keys = np.column_stack([verts, np.round(uvs.astype(np.float64), 5)])
    _, corner = np.unique(keys, axis=0, return_inverse=True)
    corner = corner.ravel()
    starts = np.cumsum(loop_total) - loop_total

    # Lan truyền số nhỏ nhất qua các mặt kề nhau đến khi không đổi nữa.
    label = np.arange(corner.max() + 1)
    while True:
        face_min = np.minimum.reduceat(label[corner], starts)
        new = label.copy()
        np.minimum.at(new, corner, np.repeat(face_min, loop_total))
        new = new[new]  # nhảy cóc để hội tụ nhanh trên island lớn
        if np.array_equal(new, label):
            return label[corner]
        label = new


def _uv_layout(mesh):
    """Đọc UV đang active và xét từng island. Trả về (uvs, loop_mat, shift, tiled).

    uvs:      mảng (số loop, 2)
    loop_mat: material index của từng loop
    shift:    số ô nguyên cần trừ để đưa island nằm trọn trong ô khác (vd U 1..2) về 0..1
    tiled:    material index -> (lo, hi) của island vượt ô nhiều nhất = texture lặp
    """
    n_poly = len(mesh.polygons)
    mat_index = np.empty(n_poly, dtype=np.int32)
    mesh.polygons.foreach_get("material_index", mat_index)
    loop_total = np.empty(n_poly, dtype=np.int32)
    mesh.polygons.foreach_get("loop_total", loop_total)
    # Loop của các polygon nằm liên tiếp theo thứ tự polygon -> lặp lại material_index theo số loop.
    loop_mat = np.repeat(mat_index, loop_total)

    uvs = np.empty(len(mesh.loops) * 2, dtype=np.float32)
    mesh.uv_layers.active.data.foreach_get("uv", uvs)
    uvs = uvs.reshape(-1, 2)
    shift = np.zeros_like(uvs)
    if not np.any((uvs < -UV_EPS) | (uvs > 1 + UV_EPS)):
        return uvs, loop_mat, shift, {}  # mọi UV trong 0..1 -> khỏi tìm island

    # Nhóm = 1 island + 1 material (island có thể trải qua nhiều material).
    island = _loop_islands(mesh, uvs, loop_total)
    pairs, loop_group = np.unique(np.stack([island, loop_mat], axis=1), axis=0, return_inverse=True)
    loop_group = loop_group.ravel()
    lo = np.full((len(pairs), 2), np.inf, dtype=np.float32)
    hi = -lo
    np.minimum.at(lo, loop_group, uvs)
    np.maximum.at(hi, loop_group, uvs)

    tile = np.floor(lo + UV_EPS)
    tile[(lo >= -UV_EPS) & (hi <= 1 + UV_EPS)] = 0  # đã nằm trong 0..1 thì để yên
    crossing = np.any(hi > tile + 1 + UV_EPS, axis=1)
    tile[crossing] = 0  # island lặp: không dời
    shift = tile[loop_group]

    tiled = {}
    for g in np.flatnonzero(crossing):
        slot = int(pairs[g, 1])
        size = (hi[g] - lo[g]).max()
        if slot not in tiled or size > (tiled[slot][1] - tiled[slot][0]).max():
            tiled[slot] = (lo[g], hi[g])
    return uvs, loop_mat, shift, tiled


def find_tiled_materials(objects):
    """Material hợp lệ nhưng có texture lặp: tên material -> (lý do, [tên object gây ra]).

    Chỉ cần 1 object làm lặp là cả material bị tính là lặp.
    Phải gọi ở Object Mode (trong Edit Mode, Blender không cho đọc UV từ mesh).
    """
    mapping = {}
    for mat in collect_materials(objects):
        sources = analyze_material(mat)[0]
        if sources is not None:
            mapping[mat.name] = sources["mapping"]

    found = {}    # tên material -> [(độ lớn, lý do, tên object)]
    layouts = {}  # tên mesh -> tiled (mesh dùng chung chỉ xét 1 lần)
    for obj in objects:
        mesh = obj.data
        if not mesh.uv_layers.active:
            continue
        if mesh.name not in layouts:
            layouts[mesh.name] = _uv_layout(mesh)[3]
        for i, slot in enumerate(obj.material_slots):
            name = slot.material.name if slot.material else None
            if name not in mapping:
                continue
            if i in layouts[mesh.name]:
                lo, hi = layouts[mesh.name][i]
                reason = "U {:.4g}..{:.4g}, V {:.4g}..{:.4g}".format(lo[0], hi[0], lo[1], hi[1])
                found.setdefault(name, []).append((float((hi - lo).max()), reason, obj.name))
            elif mapping[name]:
                found.setdefault(name, []).append((0.0, mapping[name], obj.name))

    result = {}
    for name, hits in found.items():
        hits.sort(key=lambda h: h[0], reverse=True)  # object lặp nhiều nhất đứng đầu
        result[name] = (hits[0][1], list(dict.fromkeys(h[2] for h in hits)))
    return result


def update_tiled(scene, objects):
    """Tìm material lặp, ghi danh sách vào scene cho panel hiển thị. Trả về tên các material KHÔNG gộp."""
    tiled = find_tiled_materials(objects)
    scene.gemc_tiled.clear()
    for name, (reason, object_names) in tiled.items():
        item = scene.gemc_tiled.add()
        item.name = name
        item.reason = reason
        item.objects = "\n".join(object_names)
    scene.gemc_tiled_checked = True
    return {name for name in tiled if not bpy.data.materials[name].gemc_force_atlas}


# ---------- Xử lý ảnh (numpy) ----------

def _read_pixels(img, cache):
    # Pixel của image dạng mảng (cao, rộng, 4), hàng 0 = đáy ảnh (giống UV v=0).
    # Đọc từ bộ nhớ của Blender -> ảnh Ucupaint vừa vẽ chưa lưu vẫn lấy đúng nội dung.
    arr = cache.get(img.name)
    if arr is None:
        w, h = img.size
        arr = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(arr)
        arr = arr.reshape(h, w, 4)
        cache[img.name] = arr
    return arr


def _resize(arr, w, h):
    sh, sw = arr.shape[:2]
    if (sw, sh) == (w, h):
        return arr
    if sw % w == 0 and sh % h == 0:
        # Thu nhỏ theo tỉ lệ nguyên (vd 2048 -> 512): lấy trung bình từng khối, không răng cưa.
        fx, fy = sw // w, sh // h
        return arr.reshape(h, fy, w, fx, -1).mean(axis=(1, 3))
    # Trường hợp còn lại: nội suy bilinear.
    xs = np.clip((np.arange(w) + 0.5) * sw / w - 0.5, 0, sw - 1)
    ys = np.clip((np.arange(h) + 0.5) * sh / h - 0.5, 0, sh - 1)
    x0 = np.floor(xs).astype(np.int64)
    y0 = np.floor(ys).astype(np.int64)
    x1 = np.minimum(x0 + 1, sw - 1)
    y1 = np.minimum(y0 + 1, sh - 1)
    fx = (xs - x0)[None, :, None]
    fy = (ys - y0)[:, None, None]
    top = arr[y0][:, x0] * (1 - fx) + arr[y0][:, x1] * fx
    bottom = arr[y1][:, x0] * (1 - fx) + arr[y1][:, x1] * fx
    return top * (1 - fy) + bottom * fy


def _linear_to_srgb(c):
    c = np.clip(c, 0.0, None)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)


def _sample(src, w, h, channels, cache, is_base_color=False):
    # Tạo mảng (h, w, channels) từ 1 nguồn.
    out = np.empty((h, w, channels), dtype=np.float32)
    if src[0] == "const":
        out[...] = np.array(src[1], dtype=np.float32)
        return out

    _, image_name, comps = src
    img = bpy.data.images[image_name]
    pix = _read_pixels(img, cache)
    data = np.stack([1.0 - pix[..., i] if inv else pix[..., i] for i, inv in comps], axis=-1)

    if is_base_color and img.is_float:
        # Ảnh float lưu giá trị linear; atlas PNG 8-bit dùng sRGB -> phải đổi.
        data = _linear_to_srgb(data)

    if data.shape[-1] == 3 and channels == 1:
        data = (data * LUMINANCE).sum(axis=-1, keepdims=True)
    elif data.shape[-1] == 1 and channels == 3:
        data = np.repeat(data, 3, axis=-1)

    out[...] = _resize(data, w, h)
    return out


def _bleed_rgb(rgb, alpha, steps=16):
    """Tô màu cho pixel trong suốt bằng màu pixel đặc kế bên (kéo màu ra ngoài).

    Pixel alpha = 0 không hiện nhưng khi game engine lọc bilinear / tạo mipmap,
    màu của nó vẫn bị trộn vào mép -> nếu là đen sẽ ra viền tối quanh poster.
    Kéo màu mép ra `steps` px, phần còn lại tô màu trung bình của vùng đặc.
    Chỉ đổi RGB, alpha giữ nguyên (vùng trong suốt vẫn trong suốt).
    """
    solid = alpha[..., 0] > 0.01
    if solid.all() or not solid.any():
        return rgb
    rgb = rgb.copy()
    rgb[~solid] = 0.0
    filled = solid.copy()
    for _ in range(steps):
        # Cộng màu 4 pixel lân cận đã có màu (pad cạnh để không tràn sang mép đối diện).
        c = np.pad(rgb * filled[..., None], ((1, 1), (1, 1), (0, 0)))
        n = np.pad(filled.astype(np.float32), 1)
        acc = c[:-2, 1:-1] + c[2:, 1:-1] + c[1:-1, :-2] + c[1:-1, 2:]
        cnt = n[:-2, 1:-1] + n[2:, 1:-1] + n[1:-1, :-2] + n[1:-1, 2:]
        grow = ~filled & (cnt > 0)
        if not grow.any():
            break
        rgb[grow] = acc[grow] / cnt[grow][:, None]
        filled |= grow
    rgb[~filled] = rgb[solid].mean(axis=0)
    return rgb


# ---------- Xếp ô vào atlas ----------

def _shelf_pack(rects, width, height):
    # Xếp theo "kệ": ô cao trước, lấp từ trái sang phải, hết chỗ thì lên kệ mới.
    order = sorted(range(len(rects)), key=lambda i: (rects[i][1], rects[i][0]), reverse=True)
    positions = [None] * len(rects)
    x = y = shelf_height = 0
    for i in order:
        w, h = rects[i]
        if x + w > width:
            y += shelf_height
            x = shelf_height = 0
        if w > width or y + h > height:
            return None
        positions[i] = (x, y)
        x += w
        shelf_height = max(shelf_height, h)
    return positions


def pack_power_of_two(rects, max_size):
    # Thử các kích thước Power of 2 từ nhỏ đến lớn (ưu tiên gần vuông), lấy cái đầu tiên vừa.
    total = sum(w * h for w, h in rects)
    sizes = [1 << e for e in range(15) if (1 << e) <= max_size]
    candidates = sorted(
        ((w, h) for w in sizes for h in sizes if w * h >= total),
        key=lambda s: (s[0] * s[1], abs(s[0] - s[1]), -s[0]),
    )
    for width, height in candidates:
        positions = _shelf_pack(rects, width, height)
        if positions:
            return positions, (width, height)
    return None, None


# ---------- Ghi ảnh & tạo material ----------

def _write_png(name, path, rgba, non_color):
    # Ghi atlas ra PNG (ghi đè nếu trùng). Nếu Blender đã nạp ảnh từ đúng đường dẫn này
    # (lần combine trước) thì dùng lại datablock đó, tránh sinh bản trùng "xxx.001".
    height, width = rgba.shape[:2]
    norm = os.path.normcase(os.path.abspath(path))
    img = next(
        (i for i in bpy.data.images
         if i.filepath and os.path.normcase(os.path.abspath(bpy.path.abspath(i.filepath))) == norm),
        None,
    )
    if img is None:
        img = bpy.data.images.new(name, width, height, alpha=True)
    else:
        if img.packed_file:
            img.unpack(method='REMOVE')  # bỏ bản pack cũ, từ giờ dùng file trên đĩa
        if tuple(img.size) != (width, height):
            # Atlas đổi kích thước, hoặc PNG cũ đã bị xóa (size = 0): tạo lại vùng nhớ trống
            # đúng cỡ mới. Không dùng img.scale() vì mảng pixels vẫn giữ cỡ cũ -> ghi bị lỗi.
            img.source = 'GENERATED'
            img.generated_width, img.generated_height = width, height

    img.colorspace_settings.name = 'Non-Color' if non_color else 'sRGB'
    img.pixels.foreach_set(np.ascontiguousarray(rgba, dtype=np.float32).ravel())
    img.filepath_raw = path
    img.file_format = 'PNG'
    img.save()
    if img.source != 'FILE':
        # Ảnh mới tạo là loại "Generated": nếu không đổi sang FILE, mở lại .blend
        # Blender sẽ tạo lại ảnh trống thay vì đọc file vừa lưu.
        img.source = 'FILE'
    return img


def _build_material(name, images, consts):
    # Tạo (hoặc dựng lại nếu đã có, để object dùng material cũ tự cập nhật):
    #   Image -> Principled BSDF -> Material Output
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat[ATLAS_PROP] = True  # để nút "Split Two-Sided" biết đây là material atlas
    if mat.node_tree is None:
        mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()

    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (400, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (100, 0)
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])

    def add_image(img, label, y):
        node = nodes.new("ShaderNodeTexImage")
        node.image = img
        node.label = label
        node.location = (-400, y)
        return node

    albedo = add_image(images["base"], "Base Color Atlas", 300)
    links.new(albedo.outputs["Color"], bsdf.inputs["Base Color"])
    if "alpha" in consts:
        bsdf.inputs["Alpha"].default_value = consts["alpha"]
    else:
        links.new(albedo.outputs["Alpha"], bsdf.inputs["Alpha"])

    for key, socket_name, y in (("metallic", "Metallic", 0), ("roughness", "Roughness", -300)):
        if key in images:
            node = add_image(images[key], socket_name + " Atlas", y)
            links.new(node.outputs["Color"], bsdf.inputs[socket_name])
        else:
            bsdf.inputs[socket_name].default_value = consts[key]

    if "normal" in images:
        tex = add_image(images["normal"], "Normal Atlas", -600)
        tex.location = (-650, -600)
        normal_map = nodes.new("ShaderNodeNormalMap")
        normal_map.location = (-250, -600)
        links.new(tex.outputs["Color"], normal_map.inputs["Color"])
        links.new(normal_map.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


# ---------- Chuyển UV & gộp slot ----------

def _remap_mesh(obj, transforms, atlas_mat):
    # transforms: tên material -> (ox, oy, sx, sy); UV mới = (ox + u*sx, oy + v*sy),
    # sau khi island nằm trọn trong ô khác đã được dời về 0..1.
    # Trả về số UV nằm ngoài 0..1 (sẽ lấn sang ô bên cạnh trong atlas).
    mesh = obj.data
    slot_tf = {
        i: transforms[slot.material.name]
        for i, slot in enumerate(obj.material_slots)
        if slot.material and slot.material.name in transforms
    }
    if not slot_tf:
        return 0

    uvs, loop_mat, shift, _ = _uv_layout(mesh)
    out_of_range = 0
    for i, (ox, oy, sx, sy) in slot_tf.items():
        sel = loop_mat == i
        part = uvs[sel] - shift[sel]
        out_of_range += int(np.count_nonzero(np.any((part < -UV_EPS) | (part > 1 + UV_EPS), axis=1)))
        uvs[sel, 0] = ox + part[:, 0] * sx
        uvs[sel, 1] = oy + part[:, 1] * sy
    mesh.uv_layers.active.data.foreach_set("uv", uvs.ravel())

    # Gộp các slot dùng material atlas về 1 slot (Unity: 1 slot = 1 submesh = 1 draw call).
    indices = sorted(slot_tf)
    keep = indices[0]
    mat_index = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get("material_index", mat_index)
    mat_index[np.isin(mat_index, indices)] = keep
    mesh.polygons.foreach_set("material_index", mat_index)
    obj.material_slots[keep].material = atlas_mat
    for i in reversed(indices[1:]):
        # pop() tự giảm material_index của các mặt dùng slot phía sau.
        mesh.materials.pop(index=i)
    mesh.update()
    return out_of_range


# ---------- Operator ----------

class GEMC_OT_combine(bpy.types.Operator):
    bl_idname = "gemc.combine"
    bl_label = "Combine Materials"
    bl_description = (
        "Gộp material Image/Ucupaint baked -> Principled -> Output của object đang chọn "
        "thành atlas Power of 2"
    )
    bl_options = {'REGISTER', 'UNDO'}

    # Hộp thoại Save As: có ô tên file; Blender tự nhớ tên của lần trước.
    # Thư mục mở sẵn và tên lần đầu được đặt trong invoke().
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN'})
    filename: StringProperty(
        name="File Name",
        description="Tên file atlas (trùng tên sẽ bị ghi đè)",
        subtype='FILE_NAME',
    )
    # Ô tên chuyển đỏ khi file đã tồn tại (cảnh báo sẽ ghi đè).
    check_existing: BoolProperty(default=True, options={'HIDDEN'})
    filter_glob: StringProperty(default="*.png", options={'HIDDEN'})

    def invoke(self, context, event):
        objects = selected_mesh_objects(context)
        if not objects:
            self.report({'ERROR'}, "Chưa chọn object mesh nào")
            return {'CANCELLED'}
        valid = [m.name for m in collect_materials(objects) if analyze_material(m)[0]]
        if not valid:
            self.report({'ERROR'}, "Không có material hợp lệ (Image/Ucupaint baked -> Principled -> Output)")
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')  # đọc UV phải ở Object Mode
        if update_tiled(context.scene, objects).issuperset(valid):
            self.report({'ERROR'}, "Mọi material hợp lệ đều có texture lặp, không có gì để gộp (xem danh sách trên panel)")
            return {'CANCELLED'}
        self.directory = start_directory(atlas_directory(context.scene)) or self.directory
        # Đã đặt thư mục thì Blender không tự điền tên nữa -> ô tên trống, bấm Combine sẽ báo lỗi.
        # Giữ tên lần trước; lần đầu lấy tên file .blend (vd "Guild Atlas.png").
        blend_name = os.path.splitext(bpy.path.basename(bpy.data.filepath))[0]
        self.filename = self.filename or (blend_name or "Atlas") + ".png"
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        scene = context.scene
        padding = scene.gemc_padding
        max_size = int(scene.gemc_max_size)

        base_name = os.path.splitext(bpy.path.basename(self.filename))[0].strip()
        directory = bpy.path.abspath(self.directory)
        if not base_name:
            self.report({'ERROR'}, "Chưa nhập tên file atlas")
            return {'CANCELLED'}
        if not os.path.isdir(directory):
            self.report({'ERROR'}, "Thư mục lưu atlas không tồn tại: {}".format(directory))
            return {'CANCELLED'}

        # Sửa UV / material index phải ở Object Mode, nếu không Edit Mode sẽ ghi đè lại.
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        warnings = []
        objects = []
        for obj in selected_mesh_objects(context):
            if obj.data.uv_layers.active:
                objects.append(obj)
            else:
                warnings.append("{}: không có UV map, bỏ qua object".format(obj.name))

        # 1. Phân tích material, gom các material có cùng nguồn ảnh vào cùng 1 ô.
        #    Material có texture lặp thì giữ nguyên (material, slot và UV đều không đổi).
        tiled = update_tiled(scene, objects)
        tiles = {}       # tuple nguồn -> danh sách tên material
        skipped = []
        for mat in collect_materials(objects):
            if mat.name in tiled:
                continue
            sources, reason, warns = analyze_material(mat)
            if sources is not None:
                base_img = bpy.data.images[sources["base"][1]]
                if base_img.size[0] == 0 or base_img.size[1] == 0:
                    sources, reason = None, "ảnh Base Color không có dữ liệu (mất file?)"
            if sources is None:
                skipped.append("{} ({})".format(mat.name, reason))
                continue
            warnings.extend(warns)
            key = tuple(sources[k] for k, _, _ in MAPS)
            tiles.setdefault(key, []).append(mat.name)

        if not tiles:
            self.report({'ERROR'}, "Không có material hợp lệ để gộp ({} material có texture lặp)".format(len(tiled)))
            return {'CANCELLED'}

        tile_keys = list(tiles)
        tile_sources = [dict(zip((k for k, _, _ in MAPS), key)) for key in tile_keys]

        # 2. Map nào cần xuất atlas: có ít nhất 1 ảnh, hoặc các giá trị hằng khác nhau.
        #    Không cần -> đặt thẳng giá trị hằng lên Principled của material mới.
        need = {"base": True}
        consts = {}
        for key, _, kind in MAPS[1:]:
            srcs = [s[key] for s in tile_sources]
            has_image = any(s[0] == "image" for s in srcs)
            distinct_consts = {s for s in srcs if s[0] == "const"}
            need[key] = has_image or (kind != "normal" and len(distinct_consts) > 1)
            if not need[key] and kind != "normal":
                consts[key] = srcs[0][1][0]

        # 3. Xếp ô: mỗi ô = kích thước ảnh Base Color.
        rects = [tuple(bpy.data.images[s["base"][1]].size) for s in tile_sources]
        positions, atlas_size = pack_power_of_two(rects, max_size)
        if positions is None:
            self.report({'ERROR'}, "Không xếp vừa trong atlas {0}x{0}, hãy tăng Max Atlas Size".format(max_size))
            return {'CANCELLED'}
        width, height = atlas_size

        # 4. Ghép pixel.
        atlas = {"base": np.zeros((height, width, 4), dtype=np.float32)}
        # Có material dùng alpha -> nền atlas trong suốt (vùng không có ô nào = alpha 0).
        # Không có -> alpha = 1 toàn bộ như trước.
        atlas["base"][..., 3] = 0.0 if need["alpha"] else 1.0
        transparent_tiles = 0  # số ô có pixel trong suốt (để báo cáo)
        for key, _, kind in MAPS[2:]:
            if need[key]:
                atlas[key] = np.zeros((height, width, MAP_CHANNELS[kind]), dtype=np.float32)
                if kind == "normal":
                    atlas[key][...] = FLAT_NORMAL

        cache = {}
        transforms = {}
        tile_names = [tiles[k] for k in tile_keys]
        for sources, names, (x, y), (w, h) in zip(tile_sources, tile_names, positions, rects):
            # Padding bên trong ô; ô quá nhỏ thì giảm padding để còn chỗ cho ảnh.
            pad = min(padding, (min(w, h) - 1) // 4)
            iw, ih = w - 2 * pad, h - 2 * pad

            def put(target, data):
                # Kéo dài mép ảnh ra vùng padding để mipmap không lem màu ô bên cạnh.
                target[y:y + h, x:x + w] = np.pad(data, ((pad, pad), (pad, pad), (0, 0)), mode='edge')

            rgb = _sample(sources["base"], iw, ih, 3, cache, is_base_color=True)
            if need["alpha"]:
                alpha = _sample(sources["alpha"], iw, ih, 1, cache)
                if alpha.min() < 0.99:
                    transparent_tiles += 1
                    rgb = _bleed_rgb(rgb, alpha)  # tránh viền tối quanh vùng trong suốt
                put(atlas["base"][..., 3:], alpha)
            put(atlas["base"][..., :3], rgb)
            for key, _, kind in MAPS[2:]:
                if need[key]:
                    put(atlas[key], _sample(sources[key], iw, ih, MAP_CHANNELS[kind], cache))

            transform = ((x + pad) / width, (y + pad) / height, iw / width, ih / height)
            for name in names:
                transforms[name] = transform
        cache.clear()

        # 5. Lưu PNG: <tên>.png, <tên>_Metallic.png, <tên>_Roughness.png, <tên>_Normal.png
        ones = np.ones((height, width, 1), dtype=np.float32)
        images = {"base": _write_png(base_name, os.path.join(directory, base_name + ".png"), atlas["base"], False)}
        for key, suffix in (("metallic", "_Metallic"), ("roughness", "_Roughness"), ("normal", "_Normal")):
            if key not in atlas:
                continue
            data = atlas[key]
            rgb = np.repeat(data, 3, axis=-1) if data.shape[-1] == 1 else data
            path = os.path.join(directory, base_name + suffix + ".png")
            images[key] = _write_png(base_name + suffix, path, np.concatenate([rgb, ones], axis=-1), True)
        del atlas

        # 6. Material trùng tên file atlas, rồi chuyển UV + gộp slot cho từng mesh (mỗi mesh 1 lần,
        #    tránh mesh dùng chung bị chuyển UV 2 lần).
        atlas_mat = _build_material(base_name, images, consts)

        # Ghi nhớ object 2 mặt TRƯỚC khi chuyển slot sang atlas (sau đó sẽ mất dấu).
        # Material "X_TwoSided" dùng chung ảnh với "X" nên đã nằm chung 1 ô atlas ở bước 1.
        for obj in objects:
            if any(slot.material and slot.material.name in transforms
                   and is_two_sided_material(slot.material)
                   for slot in obj.material_slots):
                obj[TWO_SIDED_PROP] = True

        out_of_range = 0
        done_meshes = set()
        for obj in objects:
            if obj.data.name in done_meshes:
                continue
            done_meshes.add(obj.data.name)
            out_of_range += _remap_mesh(obj, transforms, atlas_mat)

        scene.gemc_atlas_dir = directory  # thư mục xuất FBX mặc định

        # 7. Báo cáo.
        if out_of_range:
            warnings.append("{} UV nằm ngoài 0..1 -> sẽ lấn sang ô khác trong atlas".format(out_of_range))
        for line in skipped:
            print("[GE Material Combiner] Bỏ qua:", line)
        for name in sorted(tiled):
            print("[GE Material Combiner] Texture lặp, không gộp:", name)
        for line in warnings:
            print("[GE Material Combiner] Cảnh báo:", line)

        msg = "Gộp {} material -> {}.png ({}x{})".format(len(transforms), base_name, width, height)
        if transparent_tiles:
            msg += " | Atlas có alpha: {} ô trong suốt".format(transparent_tiles)
        if tiled:
            msg += " | Không gộp {} material texture lặp".format(len(tiled))
        if skipped:
            msg += " | Bỏ qua {} material".format(len(skipped))
        if warnings:
            msg += " | {} cảnh báo (xem System Console)".format(len(warnings))
        self.report({'WARNING'} if warnings else {'INFO'}, msg)
        return {'FINISHED'}


class GEMC_OT_detect_all(bpy.types.Operator):
    bl_idname = "gemc.detect_all"
    bl_label = "Detect All"
    bl_description = (
        "Quét toàn bộ scene, chọn mọi mesh đang hiện có UV và có ít nhất 1 material hợp lệ "
        "(Image/Ucupaint baked -> Principled -> Output)"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        # Cache kết quả theo tên material: nhiều object dùng chung material chỉ phân tích 1 lần.
        valid_cache = {}

        def has_valid_material(obj):
            for slot in obj.material_slots:
                mat = slot.material
                if mat is None:
                    continue
                if mat.name not in valid_cache:
                    valid_cache[mat.name] = analyze_material(mat)[0] is not None
                if valid_cache[mat.name]:
                    return True
            return False

        found = []
        for obj in context.view_layer.objects:
            # visible_get(): bỏ object bị ẩn (Blender không cho chọn object ẩn).
            is_target = (
                obj.type == 'MESH'
                and obj.visible_get()
                and obj.data.uv_layers.active is not None
                and has_valid_material(obj)
            )
            obj.select_set(is_target)  # bỏ chọn các object còn lại
            if is_target:
                found.append(obj)

        if not found:
            self.report({'WARNING'}, "Không tìm thấy object nào có material hợp lệ")
            return {'CANCELLED'}

        context.view_layer.objects.active = found[0]
        tiled = update_tiled(context.scene, found)
        self.report({'INFO'}, "Đã chọn {} object có material hợp lệ | {} material texture lặp sẽ không gộp".format(
            len(found), len(tiled)))
        return {'FINISHED'}


class GEMC_TiledItem(bpy.types.PropertyGroup):
    name: StringProperty()     # tên material có texture lặp
    reason: StringProperty()   # khoảng UV hoặc node Mapping gây lặp
    objects: StringProperty()  # tên các object gây ra, mỗi dòng 1 tên


class GEMC_OT_check_tiled(bpy.types.Operator):
    bl_idname = "gemc.check_tiled"
    bl_label = "Kiểm tra texture lặp"
    bl_description = (
        "Tìm material có texture lặp (UV trải qua hơn 1 ô 0..1, hoặc node Mapping khác mặc định) "
        "trên các object đang chọn. Combine cũng tự kiểm tra lại"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        objects = selected_mesh_objects(context)
        if not objects:
            self.report({'ERROR'}, "Chưa chọn object mesh nào")
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')  # đọc UV phải ở Object Mode
        update_tiled(context.scene, objects)
        self.report({'INFO'}, "{} material có texture lặp".format(len(context.scene.gemc_tiled)))
        return {'FINISHED'}


class GEMC_OT_select_tiled(bpy.types.Operator):
    bl_idname = "gemc.select_tiled"
    bl_label = "Chọn object gây lặp"
    bl_description = "Chọn các object làm material này bị tính là texture lặp"
    bl_options = {'REGISTER', 'UNDO'}

    material_name: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')  # chọn object phải ở Object Mode
        item = context.scene.gemc_tiled.get(self.material_name)
        names = item.objects.split("\n") if item else []
        found = [context.view_layer.objects.get(n) for n in names]
        visible = [o for o in found if o is not None and o.visible_get()]
        if not visible:
            self.report({'WARNING'}, "Không chọn được: object đang ẩn hoặc đã xóa/đổi tên")
            return {'CANCELLED'}
        for obj in context.view_layer.objects:
            obj.select_set(obj in visible)
        context.view_layer.objects.active = visible[0]
        return {'FINISHED'}


class GEMC_OT_mark_two_sided(bpy.types.Operator):
    bl_idname = "gemc.mark_two_sided"
    bl_label = "Mark Two-Sided"
    bl_description = "Đánh dấu / bỏ đánh dấu 2 mặt cho các object đang chọn (dùng cho nút Split Two-Sided)"
    bl_options = {'REGISTER', 'UNDO'}

    value: BoolProperty(default=True, options={'HIDDEN'})

    def execute(self, context):
        objects = selected_mesh_objects(context)
        for obj in objects:
            if self.value:
                obj[TWO_SIDED_PROP] = True
            elif TWO_SIDED_PROP in obj:
                del obj[TWO_SIDED_PROP]
        self.report({'INFO'}, "{} {} object".format("Đánh dấu 2 mặt" if self.value else "Bỏ đánh dấu", len(objects)))
        return {'FINISHED'}


class GEMC_OT_split_two_sided(bpy.types.Operator):
    bl_idname = "gemc.split_two_sided"
    bl_label = "Split Two-Sided"
    bl_description = (
        "Sau khi Combine: object được đánh dấu 2 mặt sẽ dùng bản '<atlas>_TwoSided' "
        "(chung texture với atlas, tắt Backface Culling). Object còn lại dùng atlas 1 mặt"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        objects = selected_mesh_objects(context)
        two_sided_mats = {}  # tên atlas -> material _TwoSided (tạo lại 1 lần mỗi lần bấm)

        def get_two_sided(atlas):
            mat = two_sided_mats.get(atlas.name)
            if mat is None:
                # Copy material atlas -> dùng chung datablock ảnh, không nhân đôi texture.
                # Tạo mới mỗi lần bấm để luôn khớp atlas hiện tại (kể cả khi Combine lại);
                # bản cũ (nếu có) được thay thế ở mọi chỗ đang dùng rồi xóa.
                mat = atlas.copy()
                del mat[ATLAS_PROP]
                mat[TWO_SIDED_PROP] = True
                mat.use_backface_culling = False
                name = atlas.name + TWO_SIDED_SUFFIX
                old = bpy.data.materials.get(name)
                if old is not None:
                    old.user_remap(mat)
                    bpy.data.materials.remove(old)
                mat.name = name
                two_sided_mats[atlas.name] = mat
            return mat

        changed = 0
        already = 0  # slot đã đúng (đã tách từ lần bấm trước)
        for obj in objects:
            want_two_sided = bool(obj.get(TWO_SIDED_PROP))
            for slot in obj.material_slots:
                mat = slot.material
                if mat is None:
                    continue
                if mat.get(ATLAS_PROP) and want_two_sided:
                    slot.material = get_two_sided(mat)
                    changed += 1
                elif want_two_sided and mat.get(TWO_SIDED_PROP) and mat.name.endswith(TWO_SIDED_SUFFIX):
                    already += 1
                elif (not want_two_sided and mat.get(TWO_SIDED_PROP)
                      and mat.name.endswith(TWO_SIDED_SUFFIX)):
                    # Object đã bỏ đánh dấu nhưng vẫn dùng bản 2 mặt -> trả về atlas gốc.
                    atlas = bpy.data.materials.get(mat.name[:-len(TWO_SIDED_SUFFIX)])
                    if atlas is not None and atlas.get(ATLAS_PROP):
                        slot.material = atlas
                        changed += 1

        if not changed:
            if already:
                self.report({'INFO'}, "Đã tách sẵn rồi ({} slot), không có gì cần đổi".format(already))
            else:
                self.report({'WARNING'}, "Không có object 2 mặt nào đang dùng material atlas (đã Combine chưa?)")
            return {'CANCELLED'}
        self.report({'INFO'}, "Đổi {} slot | Material 2 mặt: {}".format(
            changed, ", ".join(m.name for m in two_sided_mats.values()) or "không"))
        return {'FINISHED'}


# ---------- Gán mat cho các obj chưa có mat ----------

def is_missing_material(obj):
    """True nếu mesh không có slot nào, hoặc mọi slot đều trống."""
    return obj.type == 'MESH' and all(slot.material is None for slot in obj.material_slots)


def missing_objects(context):
    """Các object trong danh sách đã kiểm tra mà hiện vẫn còn trong view layer và vẫn thiếu mat."""
    objects = context.view_layer.objects
    found = (objects.get(item.name) for item in context.scene.gemc_missing)
    return [obj for obj in found if obj is not None and is_missing_material(obj)]


def store_missing(scene, objects):
    """Ghi lại danh sách object thiếu mat (lưu theo tên) vào scene."""
    scene.gemc_missing.clear()
    for obj in objects:
        scene.gemc_missing.add().name = obj.name
    scene.gemc_missing_index = 0


class GEMC_MissingItem(bpy.types.PropertyGroup):
    name: StringProperty()  # tên object thiếu mat


class GEMC_OT_check_missing(bpy.types.Operator):
    bl_idname = "gemc.check_missing"
    bl_label = "Kiểm tra obj thiếu mat"
    bl_description = (
        "Tìm mesh chưa có material (không có slot hoặc mọi slot đều trống). "
        "Đang chọn mesh thì chỉ kiểm tra các mesh đó, không chọn gì thì kiểm tra cả view layer"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        selected = selected_mesh_objects(context)
        objects = selected or [o for o in context.view_layer.objects if o.type == 'MESH']
        missing = [o for o in objects if is_missing_material(o)]
        store_missing(context.scene, missing)
        context.scene.gemc_missing_checked = True
        self.report({'INFO'}, "{} / {} mesh {} chưa có mat".format(
            len(missing), len(objects), "đang chọn" if selected else "trong view layer"))
        return {'FINISHED'}


class GEMC_OT_select_missing(bpy.types.Operator):
    bl_idname = "gemc.select_missing"
    bl_label = "Chọn tất cả"
    bl_description = "Chọn object thiếu mat trong viewport (object đang ẩn không chọn được)"
    bl_options = {'REGISTER', 'UNDO'}

    # Rỗng = chọn cả danh sách; có tên = chỉ chọn object đó (bấm vào 1 dòng).
    object_name: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def execute(self, context):
        scene = context.scene
        if self.object_name:
            obj = context.view_layer.objects.get(self.object_name)
            targets = [obj] if obj is not None else []
            scene.gemc_missing_index = max(scene.gemc_missing.find(self.object_name), 0)
        else:
            targets = missing_objects(context)

        visible = [o for o in targets if o.visible_get()]
        if not visible:
            self.report({'WARNING'}, "Không chọn được: object đang ẩn, đã xóa/đổi tên hoặc đã có mat")
            return {'CANCELLED'}
        for obj in context.view_layer.objects:
            obj.select_set(False)
        for obj in visible:
            obj.select_set(True)
        context.view_layer.objects.active = visible[0]
        self.report({'INFO'}, "Đã chọn {} object ({} đang ẩn)".format(
            len(visible), len(targets) - len(visible)))
        return {'FINISHED'}


class GEMC_OT_assign_missing(bpy.types.Operator):
    bl_idname = "gemc.assign_missing"
    bl_label = "Gán mat"
    bl_description = "Gán material đã chọn cho mọi object trong danh sách thiếu mat"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.scene.gemc_fill_material is not None and len(context.scene.gemc_missing) > 0

    def execute(self, context):
        mat = context.scene.gemc_fill_material
        targets = missing_objects(context)
        for obj in targets:
            # Object dùng chung mesh: object trước đã gán vào mesh thì object này
            # có mat luôn rồi -> bỏ qua để không thêm slot 2 lần.
            # Mesh/object link từ file khác (library) không sửa được -> cũng bỏ qua.
            if not is_missing_material(obj) or not (obj.is_editable and obj.data.is_editable):
                continue
            if obj.material_slots:
                for slot in obj.material_slots:
                    slot.material = mat
            else:
                obj.data.materials.append(mat)

        # Kiểm tra lại đúng danh sách cũ (không quét theo vùng chọn hiện tại, vì vùng chọn có thể đã đổi).
        remaining = missing_objects(context)
        store_missing(context.scene, remaining)
        done = len(targets) - len(remaining)
        if remaining:
            self.report({'WARNING'}, "Đã gán '{}' cho {} object, còn {} object không sửa được (link từ file khác)".format(
                mat.name, done, len(remaining)))
        else:
            self.report({'INFO'}, "Đã gán '{}' cho {} object".format(mat.name, done))
        return {'FINISHED'}


class GEMC_UL_missing(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_property, index):
        # Mỗi dòng là 1 nút: bấm vào để chọn object đó trong viewport.
        layout.operator(GEMC_OT_select_missing.bl_idname, text=item.name, icon='MESH_DATA',
                        emboss=False).object_name = item.name


# ---------- Đổi thư mục xuất FBX ----------

def fbx_exporters():
    """[(collection, exporter)] của mọi Collection Exporter FBX trong file (bỏ collection link từ file khác)."""
    return [
        (coll, exp)
        for coll in bpy.data.collections if coll.library is None
        for exp in coll.exporters
        if exp.export_properties and "fbx" in exp.export_properties.bl_rna.identifier.lower()
    ]


def atlas_directory(scene):
    """Thư mục lưu atlas: lần Combine gần nhất, hoặc đọc từ ảnh của material atlas có sẵn. Không có -> ''."""
    if scene.gemc_atlas_dir:
        return scene.gemc_atlas_dir
    # File đã Combine bằng bản addon cũ (chưa ghi lại thư mục).
    for mat in bpy.data.materials:
        if mat.get(ATLAS_PROP) and mat.node_tree:
            for node in mat.node_tree.nodes:
                if node.type == 'TEX_IMAGE' and node.image and node.image.filepath:
                    return os.path.dirname(bpy.path.abspath(node.image.filepath))
    return ""


def export_directory(scene):
    """Thư mục xuất FBX: ô trên panel, để trống thì dùng thư mục atlas."""
    folder = bpy.path.abspath(scene.gemc_export_dir) or atlas_directory(scene)
    return os.path.normpath(folder) if folder else ""


def start_directory(folder):
    """Nơi mở sẵn hộp thoại chọn file: `folder` nếu có thật, không thì thư mục chứa file .blend.

    File .blend chưa lưu -> '' (để Blender tự quyết định).
    """
    if not os.path.isdir(folder):
        folder = os.path.dirname(bpy.data.filepath)
    return os.path.join(folder, "") if folder else ""


class GEMC_OT_pick_export_dir(bpy.types.Operator):
    # Thay cho nút thư mục có sẵn của Blender, vì nút đó không cho đặt nơi mở ban đầu.
    bl_idname = "gemc.pick_export_dir"
    bl_label = "Chọn thư mục xuất"
    bl_description = "Chọn thư mục ghi file FBX (mở sẵn tại thư mục đã chọn, hoặc thư mục chứa file .blend)"
    bl_options = {'REGISTER', 'UNDO'}

    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN'})
    filter_folder: BoolProperty(default=True, options={'HIDDEN'})  # chỉ hiện thư mục

    def invoke(self, context, event):
        current = bpy.path.abspath(context.scene.gemc_export_dir)
        self.directory = start_directory(current) or self.directory
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        context.scene.gemc_export_dir = self.directory
        return {'FINISHED'}


class GEMC_OT_set_export_dir(bpy.types.Operator):
    bl_idname = "gemc.set_export_dir"
    bl_label = "Đổi thư mục xuất"
    bl_description = (
        "Đổi thư mục của mọi Collection Exporter FBX trong file này. "
        "Giữ nguyên tên file và các thiết lập khác, không tự xuất"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        folder = export_directory(context.scene)
        if not folder:
            self.report({'ERROR'}, "Chưa chọn thư mục xuất và file này chưa Combine (không có thư mục atlas)")
            return {'CANCELLED'}
        if not os.path.isdir(folder):
            self.report({'ERROR'}, "Thư mục không tồn tại: {}".format(folder))
            return {'CANCELLED'}

        # Exporter chưa đặt tên file -> lấy tên collection.
        targets = [
            (exp, bpy.path.basename(exp.filepath) or bpy.path.clean_name(coll.name) + ".fbx")
            for coll, exp in fbx_exporters()
        ]
        if not targets:
            self.report({'ERROR'}, "File này không có Collection Exporter FBX nào")
            return {'CANCELLED'}
        names = [name.lower() for _, name in targets]
        if len(set(names)) < len(names):
            # Trước đó nằm khác thư mục; dồn về 1 chỗ thì file này sẽ đè lên file kia.
            self.report({'ERROR'}, "Có 2 bộ xuất trùng tên file, hãy đổi tên trước để không ghi đè nhau")
            return {'CANCELLED'}

        for exp, name in targets:
            exp.filepath = os.path.join(folder, name)
        self.report({'INFO'}, "Đã đổi {} bộ xuất FBX sang {}".format(len(targets), folder))
        return {'FINISHED'}


# ---------- Phân loại Static / Dynamic / Prefab ----------
# Vai trò lưu ở custom property obj["geh_role"] = 'STATIC' | 'DYNAMIC' | 'PREFAB' (chỉ 1 vai trò).
# Object con chưa có vai trò riêng thì theo vai trò của cha gần nhất (vd poster gắn trên cánh tủ).
# Khi mark: object (và con chưa có vai trò riêng) được chuyển vào collection mang tên vai trò.
#   - Đã nằm trong collection đó hoặc 1 collection con của nó -> để yên (giữ cách chia nhỏ sẵn có).
#   - Collection cũ được ghi vào obj["geh_prev_collections"] để "Bỏ phân loại" trả về chỗ cũ.

ROLE_PROP = "geh_role"
PREV_COLL_PROP = "geh_prev_collections"
ROLES = (
    # (vai trò, nhãn, icon, tên scene property chứa tên collection, tên mặc định)
    ('STATIC', "Static", 'MESH_CUBE', "geh_static_collection", "Static"),
    ('DYNAMIC', "Dynamic", 'PHYSICS', "geh_dynamic_collection", "Dynamic"),
    ('PREFAB', "Prefab", 'PACKAGE', "geh_prefab_collection", "Prefab"),
)
ROLE_INFO = {r[0]: r for r in ROLES}
PREFAB_FOLDER = "Prefab"

# Giống preset "Unity_Env" của export_player_room.py
FBX_SETTINGS = dict(
    use_selection=False,
    use_visible=False,
    global_scale=1.0,
    apply_unit_scale=True,
    apply_scale_options='FBX_SCALE_UNITS',
    use_space_transform=True,
    object_types={'MESH', 'EMPTY'},
    use_mesh_modifiers=True,
    use_mesh_modifiers_render=True,
    mesh_smooth_type='FACE',
    bake_anim=False,
    axis_forward='-Z',
    axis_up='Y',
)
TEMP_COLLECTION = "__geh_export_tmp"


def effective_role(obj):
    """Vai trò của object: của chính nó, không có thì của cha gần nhất. None = chưa phân loại."""
    while obj is not None:
        role = obj.get(ROLE_PROP)
        if role in ROLE_INFO:
            return role
        obj = obj.parent
    return None


def role_collection_name(scene, role):
    return getattr(scene, ROLE_INFO[role][3]).strip() or ROLE_INFO[role][4]


def get_role_collection(scene, role, create=True):
    """Collection của vai trò; chưa có thì tạo dưới Scene Collection (create=True)."""
    name = role_collection_name(scene, role)
    coll = bpy.data.collections.get(name)
    if coll is not None and coll.library is not None:
        coll = None  # collection link từ file khác: không sửa được
    if coll is None:
        if not create:
            return None
        coll = bpy.data.collections.new(name)
    if create and coll not in scene.collection.children_recursive:
        scene.collection.children.link(coll)
    return coll


def _follow_children(obj):
    """obj + các con/cháu chưa có vai trò riêng (chúng đi theo obj)."""
    out = [obj]
    for child in obj.children:
        if child.get(ROLE_PROP) not in ROLE_INFO:
            out.extend(_follow_children(child))
    return out


def _scene_tree(scene):
    """Mọi collection thấy được trong Outliner của scene (Scene Collection + các collection con).

    Collection nằm ngoài cây này, vd 'RigidBodyWorld' của mô phỏng vật lý, không phải chỗ
    để sắp xếp object -> addon không bao giờ gỡ object ra khỏi chúng.
    """
    return {scene.collection} | set(scene.collection.children_recursive)


def _move_to_collection(obj, target, scene):
    """Chuyển obj vào `target`, giữ nguyên nếu đã nằm trong target hoặc collection con của nó.

    Chỉ đụng tới collection trong cây của scene; RigidBodyWorld... được giữ nguyên.
    """
    tree = {target} | set(target.children_recursive)
    scene_tree = _scene_tree(scene)
    current = [c for c in obj.users_collection if c in scene_tree]
    if PREV_COLL_PROP not in obj:
        # Chỉ nhớ chỗ cũ ở lần mark đầu tiên (đổi Static -> Dynamic vẫn trả về chỗ ban đầu).
        obj[PREV_COLL_PROP] = "\n".join(c.name for c in current if c.library is None)
    if not any(c in tree for c in current):
        target.objects.link(obj)
    for coll in current:
        if coll not in tree and coll.library is None:
            coll.objects.unlink(obj)


def _restore_collection(obj, scene):
    """Trả obj về collection lúc trước khi mark. Không còn collection cũ nào -> để yên."""
    names = obj.get(PREV_COLL_PROP, "")
    if PREV_COLL_PROP in obj:
        del obj[PREV_COLL_PROP]
    prev = [bpy.data.collections.get(n) for n in names.split("\n") if n]
    # Bản 2.0.0 lỡ ghi cả 'RigidBodyWorld' vào chỗ cũ -> chỉ lấy collection trong cây scene.
    scene_tree = _scene_tree(scene)
    prev = [c for c in prev if c is not None and c.library is None and c in scene_tree]
    if not prev and names and scene.collection.name in names.split("\n"):
        prev = [scene.collection]  # trước đó nằm thẳng trong Scene Collection
    if not prev:
        return False
    for coll in prev:
        if obj.name not in coll.objects:
            coll.objects.link(obj)
    role_colls = {get_role_collection(scene, r, create=False) for r in ROLE_INFO} - {None}
    for coll in list(obj.users_collection):
        if coll in role_colls or any(coll in rc.children_recursive for rc in role_colls):
            if coll not in prev:
                coll.objects.unlink(obj)
    return True


class GEMC_OT_mark_role(bpy.types.Operator):
    bl_idname = "gemc.mark_role"
    bl_label = "Phân loại"
    bl_description = (
        "Đánh dấu các object đang chọn là Static / Dynamic / Prefab và chuyển vào collection cùng tên. "
        "Object con chưa có phân loại riêng đi theo cha. Bỏ phân loại = trả về collection cũ"
    )
    bl_options = {'REGISTER', 'UNDO'}

    role: EnumProperty(
        items=[(r[0], r[1], "") for r in ROLES] + [('NONE', "Bỏ phân loại", "")],
        options={'HIDDEN'},
    )

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and bool(context.selected_objects)

    def execute(self, context):
        scene = context.scene
        selected = [o for o in context.selected_objects if o.library is None]
        if self.role == 'NONE':
            restored = 0
            for obj in selected:
                if ROLE_PROP in obj:
                    del obj[ROLE_PROP]
                for o in _follow_children(obj):
                    if PREV_COLL_PROP in o:
                        restored += _restore_collection(o, scene)
            self.report({'INFO'}, "Bỏ phân loại {} object, trả về collection cũ {} object".format(
                len(selected), restored))
            return {'FINISHED'}

        target = get_role_collection(scene, self.role)
        moved = set()
        for obj in selected:
            obj[ROLE_PROP] = self.role
        for obj in selected:
            for o in _follow_children(obj):
                if o.name not in moved:
                    moved.add(o.name)
                    _move_to_collection(o, target, scene)
        self.report({'INFO'}, "Mark {} {} object (+{} object con) -> collection '{}'".format(
            ROLE_INFO[self.role][1], len(selected), len(moved) - len(selected), target.name))
        return {'FINISHED'}


class GEMC_OT_select_role(bpy.types.Operator):
    bl_idname = "gemc.select_role"
    bl_label = "Chọn"
    bl_description = "Chọn mọi object thuộc phân loại này (tính cả object con đi theo cha, bỏ qua object đang ẩn)"
    bl_options = {'REGISTER', 'UNDO'}

    role: EnumProperty(items=[(r[0], r[1], "") for r in ROLES], options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def execute(self, context):
        found = [o for o in context.view_layer.objects if effective_role(o) == self.role]
        visible = [o for o in found if o.visible_get()]
        if not visible:
            self.report({'WARNING'}, "Không có object {} nào đang hiện".format(ROLE_INFO[self.role][1]))
            return {'CANCELLED'}
        for obj in context.view_layer.objects:
            obj.select_set(obj in visible)
        context.view_layer.objects.active = visible[0]
        self.report({'INFO'}, "Đã chọn {} object ({} đang ẩn)".format(len(visible), len(found) - len(visible)))
        return {'FINISHED'}


# ---------- Xuất FBX theo phân loại ----------

class _ExportState:
    """Tạm hiện object đang ẩn (object ẩn có thể không được tính modifier), xong thì trả lại."""

    def __init__(self, objects):
        self.objects = objects
        self.hidden = []

    def __enter__(self):
        for ob in self.objects:
            if ob.hide_get() or ob.hide_viewport:
                self.hidden.append((ob, ob.hide_get(), ob.hide_viewport))
                ob.hide_viewport = False
                ob.hide_set(False)
        bpy.context.view_layer.update()
        return self

    def __exit__(self, *exc):
        for ob, eye, viewport in self.hidden:
            ob.hide_set(eye)
            ob.hide_viewport = viewport


def _export_fbx(objects, filepath, bake_space_transform=False, embed_textures=True, **overrides):
    """Xuất đúng danh sách object qua 1 collection tạm (không đụng tới selection).

    overrides: thiết lập FBX khác với FBX_SETTINGS (vd nhân vật cần thêm rig và animation).
    """
    scene = bpy.context.scene
    tmp = bpy.data.collections.new(TEMP_COLLECTION)
    scene.collection.children.link(tmp)
    try:
        for ob in objects:
            tmp.objects.link(ob)
        bpy.context.view_layer.update()
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        bpy.ops.export_scene.fbx(
            filepath=filepath,
            collection=tmp.name,
            bake_space_transform=bake_space_transform,
            path_mode='COPY' if embed_textures else 'STRIP',
            embed_textures=embed_textures,
            **{**FBX_SETTINGS, **overrides},
        )
    finally:
        bpy.data.collections.remove(tmp)


def _hierarchy(root):
    """root + mọi con cháu cùng thuộc Prefab này (con có phân loại riêng khác thì bỏ ra)."""
    out = [root]
    for child in root.children:
        if effective_role(child) == 'PREFAB' and child.get(ROLE_PROP) != 'PREFAB':
            out.extend(_hierarchy(child))
    return out


def _export_prefab(root, filepath):
    """Xuất 1 Prefab (root + con) ở gốc tọa độ, origin ở giữa đáy, qua bản sao tạm.

    Object gốc không bị dời: chỉ bản sao được đặt lại vị trí rồi xóa sau khi xuất.
    - Root: xoay/scale được áp vào mesh -> trong Unity rotation (0,0,0), scale 1.
    - Con: giữ pivot và vị trí tương đối với root (vd cánh cửa vẫn xoay quanh bản lề).
    """
    from mathutils import Matrix, Vector

    members = [o for o in _hierarchy(root) if o.type in {'MESH', 'EMPTY'}]
    with _ExportState(members):
        depsgraph = bpy.context.evaluated_depsgraph_get()
        meshes = {}
        for ob in members:
            if ob.type == 'MESH':
                meshes[ob] = bpy.data.meshes.new_from_object(ob.evaluated_get(depsgraph))

        # Giữa đáy của cả cụm, tính trong tọa độ world.
        points = [ob.matrix_world @ v.co for ob, m in meshes.items() for v in m.vertices]
        if not points:
            points = [root.matrix_world.translation]
        lo = Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points)))
        hi = Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points)))
        offset = Matrix.Translation(-Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z)))

        names = {ob: ob.name for ob in members}
        copies = {}
        try:
            # FBX lấy tên từ object -> bản sao mượn tên món gốc trong lúc xuất.
            for ob in members:
                ob.name = "__geh_export_" + names[ob]
            for ob in members:
                copy = bpy.data.objects.new(names[ob], meshes.get(ob))
                if ob is root:
                    if ob in meshes:
                        meshes[ob].transform(offset @ ob.matrix_world)  # áp hết vào mesh
                    copy.matrix_world = Matrix.Identity(4)
                else:
                    copy.matrix_world = offset @ ob.matrix_world
                copies[ob] = copy
            for ob, copy in copies.items():
                parent = ob.parent
                while parent is not None and parent not in copies:
                    parent = parent.parent
                if ob is not root and parent is not None:
                    world = copy.matrix_world.copy()
                    copy.parent = copies[parent]
                    copy.matrix_world = world
            # Không nhúng texture: dùng chung material/atlas với phòng, file nhẹ hơn nhiều.
            _export_fbx(list(copies.values()), filepath, bake_space_transform=True, embed_textures=False)
        finally:
            for copy in copies.values():
                bpy.data.objects.remove(copy)
            for mesh in meshes.values():
                bpy.data.meshes.remove(mesh)
            for ob, name in names.items():
                ob.name = name


def role_objects(scene):
    """Object đã phân loại trong scene, chia theo vai trò. Prefab chỉ lấy root (không tính con)."""
    groups = {role: [] for role in ROLE_INFO}
    for ob in scene.objects:
        role = effective_role(ob)
        if role is None or ob.library is not None:
            continue
        if role == 'PREFAB':
            if ob.get(ROLE_PROP) == 'PREFAB' and effective_role(ob.parent) != 'PREFAB':
                groups[role].append(ob)
        elif ob.type == 'MESH':
            groups[role].append(ob)
    return groups


def export_base_name(scene):
    name = scene.geh_export_name.strip()
    return name or os.path.splitext(bpy.path.basename(bpy.data.filepath))[0] or "Scene"


class GEMC_OT_export_roles(bpy.types.Operator):
    bl_idname = "gemc.export_roles"
    bl_label = "Xuất FBX theo phân loại"
    bl_description = (
        "Static -> '<tên> Static.fbx', Dynamic -> '<tên> Dynamic.fbx', mỗi Prefab (kèm object con) "
        "-> Prefab/<tên món>.fbx với origin ở giữa đáy. Ghi đè file cũ, không sửa object trong scene"
    )
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def execute(self, context):
        scene = context.scene
        folder = export_directory(scene)
        if not folder:
            self.report({'ERROR'}, "Chưa chọn thư mục xuất (và file chưa Combine nên không có thư mục atlas)")
            return {'CANCELLED'}
        if not os.path.isdir(folder):
            self.report({'ERROR'}, "Thư mục không tồn tại: {}".format(folder))
            return {'CANCELLED'}

        groups = role_objects(scene)
        if not any(groups.values()):
            self.report({'ERROR'}, "Chưa có object nào được phân loại Static / Dynamic / Prefab")
            return {'CANCELLED'}

        base = export_base_name(scene)
        written = []
        for role in ('STATIC', 'DYNAMIC'):
            objs = groups[role]
            if objs:
                path = os.path.join(folder, "{} {}.fbx".format(base, ROLE_INFO[role][1]))
                with _ExportState(objs):
                    _export_fbx(objs, path)
                written.append(os.path.basename(path))

        # Giữ dấu cách trong tên (vd "Folded Shirt.fbx"), chỉ thay ký tự Windows không cho dùng.
        names = ["".join("_" if ch in '<>:"/\\|?*' else ch for ch in ob.name.strip()) for ob in groups['PREFAB']]
        if len({n.lower() for n in names}) < len(names):
            self.report({'WARNING'}, "Có Prefab trùng tên file, file sau sẽ đè file trước")
        for ob, name in zip(groups['PREFAB'], names):
            _export_prefab(ob, os.path.join(folder, PREFAB_FOLDER, name + ".fbx"))

        materials = {s.material for role in ROLE_INFO for ob in groups[role]
                     for s in ob.material_slots if s.material}
        msg = "Xuất vào {}: Static {} obj, Dynamic {} obj, Prefab {} file".format(
            folder, len(groups['STATIC']), len(groups['DYNAMIC']), len(groups['PREFAB']))
        if materials and not any(m.get(ATLAS_PROP) for m in materials):
            # File gốc còn material Ucupaint riêng lẻ; bản cho Unity nên dùng material đã gộp atlas.
            self.report({'WARNING'}, msg + " | Chưa có material atlas nào (chưa Combine?)")
        else:
            self.report({'INFO'}, msg)
        return {'FINISHED'}


# ---------- Nhân vật: apply modifier mà vẫn giữ shape key ----------
# Blender không cho apply modifier trên mesh có shape key. Cách làm ở đây:
#   1. Tạo bản sao tạm không có shape key, chỉ còn các modifier cần apply.
#   2. Đưa tọa độ của từng shape key vào bản sao, cho modifier tính, lấy tọa độ kết quả.
#   3. Dựng lại shape key trên mesh mới từ các tọa độ đó.
# Modifier Armature được giữ thì vẫn là modifier (không apply), vì apply sẽ mất liên kết với rig.
# Subdivision dùng cấp của viewport (cấp đang thấy trên màn hình), không phải cấp render.

CHAR_BACKUP_COLLECTION = "Nhân vật gốc"
CHAR_BACKUP_SUFFIX = "_goc"


def enabled_modifiers(obj):
    """Modifier đang bật ở viewport hoặc render (vd Solidify viền thường chỉ bật render)."""
    return [m for m in obj.modifiers if m.show_viewport or m.show_render]


def character_meshes(context):
    return [o for o in selected_mesh_objects(context) if o.library is None and enabled_modifiers(o)]


def find_body(scene, objects):
    """Object làm chuẩn: ô Body do người dùng chọn; không thì tên có 'body', nhiều modifier nhất.

    Body do lần quét trước tự nhận thì nhận lại từ đầu, vì lần đó có thể chưa chọn đủ mesh
    (vd chỉ chọn mesh đầu 'Akari_Body.001').
    """
    body = scene.geh_char_body
    if body in objects and body.name != scene.geh_char_body_auto:
        return body
    named = [o for o in objects if "body" in o.name.lower()]
    # Bằng số modifier thì lấy mesh nhiều đỉnh hơn (thân thường nhiều hơn đầu).
    body = max(named or objects, key=lambda o: (len(enabled_modifiers(o)), len(o.data.vertices)))
    scene.geh_char_body_auto = body.name
    return body


class GEMC_CharModifier(bpy.types.PropertyGroup):
    # name (có sẵn) = tên modifier. Modifier cùng tên + cùng loại trên các object dùng chung 1 lựa chọn.
    mod_type: StringProperty()
    info: StringProperty()
    on_body: BoolProperty()
    choice: EnumProperty(
        name="Lựa chọn",
        items=(
            ('KEEP', "Giữ", "Apply vào mesh, vẫn còn shape key (riêng Armature được giữ nguyên để rig chạy)"),
            ('DROP', "Bỏ", "Xóa modifier, không apply"),
        ),
        default='KEEP',
    )


class GEMC_OT_scan_modifiers(bpy.types.Operator):
    bl_idname = "gemc.scan_modifiers"
    bl_label = "Quét modifier"
    bl_description = (
        "Liệt kê modifier đang bật (viewport hoặc render) trên các object đang chọn, "
        "modifier của body đứng trước"
    )
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return bool(selected_mesh_objects(context))

    def execute(self, context):
        scene = context.scene
        objects = character_meshes(context)
        if not objects:
            self.report({'WARNING'}, "Các object đang chọn không có modifier nào đang bật")
            return {'CANCELLED'}
        body = find_body(scene, objects)
        scene.geh_char_body = body

        # Quét lại thì vẫn nhớ lựa chọn cũ. Solidify (viền) mặc định Bỏ.
        old = {(i.mod_type, i.name): i.choice for i in scene.geh_char_modifiers}
        found = {}
        for obj in [body] + [o for o in objects if o != body]:
            for mod in enabled_modifiers(obj):
                found.setdefault((mod.type, mod.name), (obj, mod))
        scene.geh_char_modifiers.clear()
        for key, (obj, mod) in found.items():
            item = scene.geh_char_modifiers.add()
            item.mod_type, item.name = key
            item.on_body = obj == body
            item.choice = old.get(key, 'DROP' if mod.type == 'SOLIDIFY' else 'KEEP')
            if mod.type == 'SUBSURF':
                item.info = "cấp {}".format(mod.levels)
            elif not mod.show_viewport:
                item.info = "chỉ bật render"
        self.report({'INFO'}, "Chuẩn: {}. {} modifier trên {} object".format(
            body.name, len(found), len(objects)))
        return {'FINISHED'}


def _evaluate_shapes(context, obj, applied):
    """Tính mesh sau modifier. Trả về (mesh mới, [tọa độ từng shape key]); không sửa obj."""
    src = obj.data
    keys = src.shape_keys.key_blocks if src.shape_keys else []
    tmp = obj.copy()
    tmp.data = src.copy()
    result = None
    try:
        tmp.animation_data_clear()
        tmp.shape_key_clear()
        for mod in list(tmp.modifiers):
            if mod.name in applied:
                mod.show_viewport = True
            else:
                tmp.modifiers.remove(mod)
        context.scene.collection.objects.link(tmp)
        tmp.hide_viewport = False

        def evaluate(key):
            if key is not None:
                co = np.empty(len(src.vertices) * 3, dtype=np.float32)
                key.data.foreach_get("co", co)
                tmp.data.vertices.foreach_set("co", co)
                tmp.data.update()
            depsgraph = context.evaluated_depsgraph_get()
            return bpy.data.meshes.new_from_object(
                tmp.evaluated_get(depsgraph), preserve_all_data_layers=True, depsgraph=depsgraph)

        result = evaluate(src.shape_keys.reference_key if keys else None)
        shapes = []
        for key in keys:
            mesh = evaluate(key)
            same = len(mesh.vertices) == len(result.vertices)
            co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", co)
            bpy.data.meshes.remove(mesh)
            if not same:
                raise ValueError("{}: shape key '{}' làm số đỉnh thay đổi sau modifier "
                                 "(thường do Mirror Merge, Weld hoặc Decimate)".format(obj.name, key.name))
            shapes.append(co)
        return result, shapes
    except Exception:
        if result is not None:
            bpy.data.meshes.remove(result)
        raise
    finally:
        tmp_mesh = tmp.data
        bpy.data.objects.remove(tmp)
        bpy.data.meshes.remove(tmp_mesh)


def _rebuild_shape_keys(obj, old, shapes):
    """Dựng lại shape key trên mesh mới của obj: tên, thứ tự, giá trị, action và driver."""
    for key, co in zip(old.key_blocks, shapes):
        obj.shape_key_add(name=key.name, from_mix=False).data.foreach_set("co", co)
    new = obj.data.shape_keys
    for key, src in zip(new.key_blocks, old.key_blocks):
        key.slider_min, key.slider_max = src.slider_min, src.slider_max
        key.value = src.value
        key.mute = src.mute
        key.vertex_group = src.vertex_group
        key.interpolation = src.interpolation
        key.relative_key = new.key_blocks[src.relative_key.name]
    new.use_relative = old.use_relative
    name, old.name = old.name, old.name + CHAR_BACKUP_SUFFIX
    new.name = name
    anim = old.animation_data
    if anim is not None:
        target = new.animation_data_create()
        target.action = anim.action
        if anim.action is not None and anim.action_slot is not None:
            target.action_slot = anim.action_slot
        for driver in anim.drivers:
            target.drivers.from_existing(src_driver=driver)


def _backup_collection(scene):
    coll = bpy.data.collections.get(CHAR_BACKUP_COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(CHAR_BACKUP_COLLECTION)
    if coll not in scene.collection.children_recursive:
        scene.collection.children.link(coll)
    coll.hide_viewport = coll.hide_render = True
    return coll


class GEMC_OT_apply_modifiers(bpy.types.Operator):
    bl_idname = "gemc.apply_modifiers"
    bl_label = "Apply, giữ shape key"
    bl_description = (
        "Trên các object đang chọn: apply modifier chọn Giữ (vẫn còn shape key), xóa modifier chọn Bỏ. "
        "Armature chọn Giữ vẫn là modifier để rig chạy"
    )
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return (context.mode == 'OBJECT' and bool(context.scene.geh_char_modifiers)
                and bool(selected_mesh_objects(context)))

    def execute(self, context):
        scene = context.scene
        choices = {(i.mod_type, i.name): i.choice for i in scene.geh_char_modifiers}
        objects = character_meshes(context)
        if not objects:
            self.report({'WARNING'}, "Các object đang chọn không có modifier nào đang bật")
            return {'CANCELLED'}
        for obj in objects:
            for mod in enabled_modifiers(obj):
                if (mod.type, mod.name) not in choices:
                    self.report({'ERROR'}, "{}: modifier '{}' chưa có trong danh sách, hãy Quét lại".format(
                        obj.name, mod.name))
                    return {'CANCELLED'}

        # Tính hết trước rồi mới thay mesh: có lỗi giữa chừng thì chưa object nào bị sửa.
        results = []
        simplify = scene.render.use_simplify
        scene.render.use_simplify = False  # Simplify làm giảm cấp Subdivision
        context.window_manager.progress_begin(0, len(objects))
        try:
            for i, obj in enumerate(objects):
                applied = {m.name for m in enabled_modifiers(obj)
                           if m.type != 'ARMATURE' and choices[(m.type, m.name)] == 'KEEP'}
                results.append((obj, applied, *_evaluate_shapes(context, obj, applied)))
                context.window_manager.progress_update(i + 1)
        except (ValueError, RuntimeError) as error:
            for _, _, mesh, _ in results:
                bpy.data.meshes.remove(mesh)
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        finally:
            scene.render.use_simplify = simplify
            context.window_manager.progress_end()

        n_keys = 0
        for obj, applied, mesh, shapes in results:
            old = obj.data
            if scene.geh_char_backup:
                # Bản gốc giữ mesh cũ + đủ modifier, nằm trong collection ẩn.
                backup = obj.copy()
                backup.name = obj.name + CHAR_BACKUP_SUFFIX
                # Gỡ khỏi rig (vẫn đứng nguyên chỗ, Armature vẫn trỏ tới rig) và bỏ phân loại,
                # để mark / xuất FBX theo rig không kéo bản gốc theo.
                backup.parent = None
                backup.matrix_world = obj.matrix_world
                for prop in (ROLE_PROP, PREV_COLL_PROP):
                    if prop in backup:
                        del backup[prop]
                _backup_collection(scene).objects.link(backup)
            name, old.name = old.name, old.name + CHAR_BACKUP_SUFFIX
            obj.data = mesh
            mesh.name = name
            for mod in list(enabled_modifiers(obj)):
                if mod.name in applied or choices[(mod.type, mod.name)] == 'DROP':
                    obj.modifiers.remove(mod)
            if shapes:
                _rebuild_shape_keys(obj, old.shape_keys, shapes)
                n_keys += len(shapes)
            if old.users == 0:
                bpy.data.meshes.remove(old)
        self.report({'INFO'}, "Đã apply {} object, giữ {} shape key".format(len(results), n_keys))
        return {'FINISHED'}


# ---------- Xuất FBX nhân vật ----------

def character_rig(context):
    """Rig để xuất: của object đang chọn (ưu tiên object active), không có thì của ô Body."""
    active = context.active_object
    candidates = [active] if active is not None and active.select_get() else []
    candidates += context.selected_objects
    if context.scene.geh_char_body is not None:
        candidates.append(context.scene.geh_char_body)
    for obj in candidates:
        rig = obj if obj.type == 'ARMATURE' else obj.find_armature()
        if rig is not None:
            return rig
    return None


def rig_meshes(scene, rig):
    """Mesh đang hiện, đi theo rig (qua modifier Armature hoặc gắn thẳng vào rig / xương)."""
    return [o for o in scene.objects if o.type == 'MESH' and o.visible_get()
            and (o.parent == rig or o.find_armature() == rig)]


class GEMC_OT_export_character(bpy.types.Operator):
    bl_idname = "gemc.export_character"
    bl_label = "Xuất FBX nhân vật"
    bl_description = (
        "Xuất rig, các mesh đang hiện của rig và mọi action ra '<tên>.fbx' (không có đuôi). "
        "Ghi đè file cũ, không sửa object trong scene"
    )
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def execute(self, context):
        scene = context.scene
        folder = export_directory(scene)
        if not folder or not os.path.isdir(folder):
            self.report({'ERROR'}, "Chưa chọn thư mục xuất, hoặc thư mục không tồn tại: {}".format(folder))
            return {'CANCELLED'}
        rig = character_rig(context)
        meshes = rig_meshes(scene, rig) if rig is not None else []
        if not meshes:
            self.report({'ERROR'}, "Chưa thấy nhân vật: hãy chọn rig hoặc 1 mesh của nhân vật")
            return {'CANCELLED'}
        # FBX của Blender bỏ qua modifier trên mesh có shape key, còn mesh khác thì vẫn apply
        # -> các phần sẽ không khớp nhau, nên phải apply ở panel Nhân vật trước.
        pending = [o.name for o in meshes if any(m.type != 'ARMATURE' for m in enabled_modifiers(o))]
        if pending:
            self.report({'ERROR'}, "Còn modifier chưa apply ở panel Nhân vật: {}".format(", ".join(pending)))
            return {'CANCELLED'}

        path = os.path.join(folder, export_base_name(scene) + ".fbx")
        objects = [rig] + meshes
        with _ExportState(objects):
            _export_fbx(
                objects, path, embed_textures=False,
                object_types={'ARMATURE', 'MESH'},
                add_leaf_bones=False,
                bake_anim=True,
                bake_anim_use_all_actions=True,  # mỗi action thành 1 clip trong Unity
                bake_anim_use_nla_strips=False,
            )
        self.report({'INFO'}, "Đã xuất {}: {} + {} mesh".format(path, rig.name, len(meshes)))
        return {'FINISHED'}


# ---------- Panel ----------

def _section(layout, idname, title, icon, default_closed=False):
    """Mục gập được (Blender tự nhớ trạng thái mở/đóng). Trả về body, None nếu đang đóng."""
    header, body = layout.panel(idname, default_closed=default_closed)
    header.label(text=title, icon=icon)
    return body


# Tab GE Helper có 3 panel: Môi trường, Nhân vật, Export.

class GEMC_PT_panel(bpy.types.Panel):
    bl_label = "Môi trường"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "GE Helper"
    bl_order = 0

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        objects = selected_mesh_objects(context)
        tiled_names = {
            item.name for item in scene.gemc_tiled
            if item.name in bpy.data.materials and not bpy.data.materials[item.name].gemc_force_atlas
        }

        body = _section(layout, "geh_atlas", "Gộp Atlas", 'IMAGE_DATA')
        if body:
            self.draw_atlas(body, scene, objects, tiled_names)
        body = _section(layout, "geh_two_sided", "Mark 2 Mặt", 'MOD_SOLIDIFY')
        if body:
            self.draw_two_sided(body, objects)
        body = _section(layout, "geh_tiled", "Texture lặp", 'TEXTURE')
        if body:
            self.draw_tiled(body, scene)
        body = _section(layout, "geh_missing", "Gán mat cho các obj này", 'MATERIAL')
        if body:
            self.draw_missing(body, scene)
        body = _section(layout, "geh_roles", "Phân loại Static / Dynamic / Prefab", 'OUTLINER_COLLECTION')
        if body:
            self.draw_roles(body, context)

    def draw_atlas(self, layout, scene, objects, tiled_names):
        col = layout.column(align=True)
        col.prop(scene, "gemc_max_size")
        col.prop(scene, "gemc_padding")

        layout.operator(GEMC_OT_detect_all.bl_idname, icon='VIEWZOOM')

        row = layout.row()
        row.scale_y = 1.5
        row.operator(GEMC_OT_combine.bl_idname, icon='IMAGE_DATA')

        # Xem trước material nào được gộp / bị bỏ qua.
        box = layout.box()
        # Bấm vào tiêu đề để ẩn/hiện danh sách; đang ẩn thì không cần phân tích material.
        show = scene.gemc_show_selected
        box.prop(scene, "gemc_show_selected", text="Đang chọn: {} mesh".format(len(objects)),
                 icon='TRIA_DOWN' if show else 'TRIA_RIGHT', emboss=False)
        for mat in collect_materials(objects) if show else ():
            sources, reason, _ = analyze_material(mat)
            if mat.name in tiled_names:
                box.label(text="{} — texture lặp".format(mat.name), icon='X')
            elif sources is not None:
                box.label(text=mat.name, icon='CHECKMARK')
            else:
                box.label(text="{} — {}".format(mat.name, reason), icon='X')

    def draw_two_sided(self, layout, objects):
        # Tách atlas 1 mặt / 2 mặt (chạy sau Combine). Độc lập với phân loại Static/Dynamic/Prefab.
        n_two = sum(1 for o in objects if o.get(TWO_SIDED_PROP))
        col = layout.column(align=True)
        row = col.row(align=True)
        row.operator(GEMC_OT_mark_two_sided.bl_idname, text="Mark 2 Mặt").value = True
        row.operator(GEMC_OT_mark_two_sided.bl_idname, text="Bỏ Mark").value = False
        col.operator(GEMC_OT_split_two_sided.bl_idname, icon='MOD_SOLIDIFY')
        col.label(text="Đánh dấu 2 mặt: {} / {} mesh".format(n_two, len(objects)))

    def draw_roles(self, layout, context):
        scene = context.scene
        col = layout.column(align=True)
        row = col.row(align=True)
        for role, label, icon, _, _ in ROLES:
            row.operator(GEMC_OT_mark_role.bl_idname, text=label, icon=icon).role = role
        col.operator(GEMC_OT_mark_role.bl_idname, text="Bỏ phân loại", icon='X').role = 'NONE'

        counts = {role: 0 for role in ROLE_INFO}
        for ob in scene.objects:
            role = effective_role(ob)
            if role:
                counts[role] += 1
        box = layout.box()
        for role, label, icon, prop, _ in ROLES:
            row = box.row(align=True)
            row.label(text="{}: {} obj".format(label, counts[role]), icon=icon)
            row.operator(GEMC_OT_select_role.bl_idname, text="Chọn", icon='RESTRICT_SELECT_OFF').role = role
        active = context.active_object
        if active is not None:
            role = effective_role(active)
            own = active.get(ROLE_PROP) in ROLE_INFO
            box.label(text="{}: {}".format(active.name, (ROLE_INFO[role][1] + ("" if own else " (theo cha)"))
                                           if role else "chưa phân loại"))

        # Tên collection cho từng vai trò (đổi được, vd "Room Static" của file có sẵn).
        sub = layout.column(align=True)
        sub.label(text="Tên collection:")
        for role, label, _, prop, _ in ROLES:
            sub.prop(scene, prop, text=label)

    def draw_tiled(self, layout, scene):
        # Material có texture lặp: không gộp, trừ khi bật "Ép gộp".
        # Đọc kết quả đã lưu (không xét UV ở đây vì panel vẽ lại liên tục, sẽ giật).
        box = layout
        box.operator(GEMC_OT_check_tiled.bl_idname, icon='VIEWZOOM')
        if scene.gemc_tiled_checked:
            # Bấm vào tiêu đề để ẩn/hiện danh sách material lặp.
            box.prop(scene, "gemc_show_tiled", text="Texture lặp: {} mat".format(len(scene.gemc_tiled)),
                     icon='TRIA_DOWN' if scene.gemc_show_tiled else 'TRIA_RIGHT', emboss=False)
        for item in scene.gemc_tiled if scene.gemc_show_tiled else ():
            mat = bpy.data.materials.get(item.name)
            if mat is None:
                continue
            names = item.objects.split("\n")
            col = box.column(align=True)
            row = col.row(align=True)
            row.label(text=mat.name, icon='CHECKMARK' if mat.gemc_force_atlas else 'X')
            row.prop(mat, "gemc_force_atlas", toggle=True)
            # Bấm vào tên object để chọn các object gây lặp.
            more = " +{} obj".format(len(names) - 1) if len(names) > 1 else ""
            col.operator(GEMC_OT_select_tiled.bl_idname, text=names[0] + more,
                         icon='RESTRICT_SELECT_OFF').material_name = item.name
            col.label(text=item.reason)

    def draw_missing(self, layout, scene):
        # Tìm object chưa có mat và gán 1 mat thay thế.
        box = layout
        box.operator(GEMC_OT_check_missing.bl_idname, icon='VIEWZOOM')
        if scene.gemc_missing_checked:
            # Bấm vào tiêu đề để ẩn/hiện danh sách object thiếu mat.
            box.prop(scene, "gemc_show_missing", text="Thiếu mat: {} obj".format(len(scene.gemc_missing)),
                     icon='TRIA_DOWN' if scene.gemc_show_missing else 'TRIA_RIGHT', emboss=False)
        if scene.gemc_missing and scene.gemc_show_missing:
            box.template_list("GEMC_UL_missing", "", scene, "gemc_missing",
                              scene, "gemc_missing_index", rows=3, maxrows=10)
        if scene.gemc_missing:
            box.operator(GEMC_OT_select_missing.bl_idname, icon='RESTRICT_SELECT_OFF')
        box.prop(scene, "gemc_fill_material", text="Mat")
        box.operator(GEMC_OT_assign_missing.bl_idname, icon='CHECKMARK')


class GEMC_PT_character(bpy.types.Panel):
    bl_label = "Nhân vật"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "GE Helper"
    bl_order = 1

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        layout.prop(scene, "geh_char_body", text="Body")
        layout.operator(GEMC_OT_scan_modifiers.bl_idname, icon='VIEWZOOM')
        items = scene.geh_char_modifiers
        if not items:
            return
        for on_body, title in ((True, "Modifier của body:"), (False, "Chỉ có trên object khác:")):
            group = [i for i in items if i.on_body == on_body]
            if not group:
                continue
            col = layout.box().column(align=True)
            col.label(text=title)
            for item in group:
                split = col.split(factor=0.6)
                info = "giữ cho rig" if item.mod_type == 'ARMATURE' and item.choice == 'KEEP' else item.info
                split.label(text="{} ({})".format(item.name, info) if info else item.name)
                split.row(align=True).prop(item, "choice", expand=True)
        layout.prop(scene, "geh_char_backup")
        row = layout.row()
        row.scale_y = 1.3
        row.operator(GEMC_OT_apply_modifiers.bl_idname, icon='CHECKMARK')


class GEMC_PT_export(bpy.types.Panel):
    bl_label = "Export"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "GE Helper"
    bl_order = 2

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        # Thư mục xuất FBX: hiện nơi ghi của từng bộ xuất để không đè nhầm bản khác.
        box = layout
        row = box.row(align=True)
        row.prop(scene, "gemc_export_dir", text="")
        row.operator(GEMC_OT_pick_export_dir.bl_idname, text="", icon='FILE_FOLDER')
        folder = export_directory(scene)
        if not scene.gemc_export_dir:
            box.label(text="Trống: dùng thư mục atlas" if folder else "Trống: chưa có thư mục atlas")
        box.operator(GEMC_OT_set_export_dir.bl_idname, icon='CHECKMARK')
        for coll, exp in fbx_exporters():
            path = os.path.normpath(bpy.path.abspath(exp.filepath)) if exp.filepath else ""
            current = os.path.dirname(path)
            same = bool(folder) and os.path.normcase(current) == os.path.normcase(folder)
            col = box.column(align=True)
            # Dấu tick = đang trỏ đúng thư mục xuất ở trên.
            col.label(text="{}: {}".format(coll.name, os.path.basename(path) or "chưa đặt"),
                      icon='CHECKMARK' if same else 'ERROR')
            # Panel hẹp nên chỉ hiện 3 cấp thư mục cuối.
            parts = current.split(os.sep)
            col.label(text=current if len(parts) <= 3 else os.sep.join(["..."] + parts[-3:]))

        # Xuất theo phân loại Static / Dynamic / Prefab vào cùng thư mục ở trên.
        box = layout.box()
        box.prop(scene, "geh_export_name", text="Tên")
        box.prop(scene, "geh_export_character")
        base = export_base_name(scene)
        col = box.column(align=True)
        if scene.geh_export_character:
            # Nhân vật: 1 file, không có đuôi Static / Dynamic.
            rig = character_rig(context)
            col.label(text="{}.fbx".format(base))
            col.label(text="{} + {} mesh, kèm animation".format(rig.name, len(rig_meshes(scene, rig)))
                      if rig is not None else "Chọn rig hoặc 1 mesh của nhân vật")
            row = box.row()
            row.scale_y = 1.3
            row.operator(GEMC_OT_export_character.bl_idname, icon='EXPORT')
            return
        col.label(text="{} Static.fbx / {} Dynamic.fbx".format(base, base))
        col.label(text="{}/<tên món>.fbx (origin giữa đáy)".format(PREFAB_FOLDER))
        row = box.row()
        row.scale_y = 1.3
        row.operator(GEMC_OT_export_roles.bl_idname, icon='EXPORT')


# ---------- Register ----------

_classes = (
    GEMC_OT_combine,
    GEMC_OT_detect_all,
    GEMC_TiledItem,
    GEMC_OT_check_tiled,
    GEMC_OT_select_tiled,
    GEMC_OT_pick_export_dir,
    GEMC_OT_set_export_dir,
    GEMC_OT_mark_two_sided,
    GEMC_OT_split_two_sided,
    GEMC_MissingItem,
    GEMC_OT_check_missing,
    GEMC_OT_select_missing,
    GEMC_OT_assign_missing,
    GEMC_UL_missing,
    GEMC_OT_mark_role,
    GEMC_OT_select_role,
    GEMC_OT_export_roles,
    GEMC_CharModifier,
    GEMC_OT_scan_modifiers,
    GEMC_OT_apply_modifiers,
    GEMC_OT_export_character,
    GEMC_PT_panel,
    GEMC_PT_character,
    GEMC_PT_export,
)


def register():
    for c in _classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.gemc_padding = IntProperty(
        name="Padding (px)",
        description=(
            "Viền đệm quanh mỗi ảnh trong atlas, chống lem màu khi game engine tạo mipmap. "
            "Ảnh được thu nhỏ một chút để chừa viền, 0 = giữ nguyên pixel"
        ),
        default=4,
        min=0,
        max=64,
    )
    bpy.types.Scene.gemc_max_size = EnumProperty(
        name="Max Atlas Size",
        description="Kích thước atlas tối đa (atlas thực tế là Power of 2 nhỏ nhất vừa đủ)",
        items=[(str(s), str(s), "") for s in (1024, 2048, 4096, 8192, 16384)],
        default="8192",
    )
    bpy.types.Scene.gemc_show_selected = BoolProperty(
        name="Ẩn/hiện danh sách",
        description="Ẩn/hiện danh sách material của các object đang chọn",
        default=True,
    )
    bpy.types.Scene.gemc_show_missing = BoolProperty(
        name="Ẩn/hiện danh sách",
        description="Ẩn/hiện danh sách object thiếu mat",
        default=True,
    )
    # Danh sách material có texture lặp (kết quả lần kiểm tra gần nhất).
    bpy.types.Scene.gemc_tiled = CollectionProperty(type=GEMC_TiledItem)
    bpy.types.Scene.gemc_tiled_checked = BoolProperty()
    bpy.types.Scene.gemc_show_tiled = BoolProperty(
        name="Ẩn/hiện danh sách",
        description="Ẩn/hiện danh sách material có texture lặp",
        default=False,
    )
    # Lưu trên chính material nên kiểm tra lại không mất lựa chọn.
    bpy.types.Material.gemc_force_atlas = BoolProperty(
        name="Ép gộp",
        description="Vẫn gộp material này vào atlas dù texture lặp (phần UV ngoài 0..1 sẽ lấn sang ô khác)",
    )
    bpy.types.Scene.gemc_export_dir = StringProperty(
        name="Thư mục xuất",
        description="Thư mục ghi file FBX. Để trống = dùng chung thư mục với atlas",
    )
    bpy.types.Scene.gemc_atlas_dir = StringProperty()  # Combine tự ghi, không hiện trên panel
    # Danh sách object thiếu mat + material dùng để gán.
    bpy.types.Scene.gemc_missing = CollectionProperty(type=GEMC_MissingItem)
    bpy.types.Scene.gemc_missing_index = IntProperty()
    bpy.types.Scene.gemc_missing_checked = BoolProperty()  # đã bấm kiểm tra lần nào chưa
    bpy.types.Scene.gemc_fill_material = PointerProperty(
        name="Mat",
        description="Material sẽ gán cho các object chưa có mat",
        type=bpy.types.Material,
    )
    # Tên collection của từng phân loại + tên gốc của file FBX khi xuất theo phân loại.
    for role, label, _, prop, default in ROLES:
        setattr(bpy.types.Scene, prop, StringProperty(
            name=label,
            description="Collection chứa object {} (chưa có thì tự tạo khi mark)".format(label),
            default=default,
        ))
    bpy.types.Scene.geh_export_name = StringProperty(
        name="Tên file",
        description="Tên gốc của FBX: '<tên> Static.fbx', '<tên> Dynamic.fbx'. Để trống = tên file .blend",
    )
    bpy.types.Scene.geh_export_character = BoolProperty(
        name="Là nhân vật",
        description="Xuất '<tên>.fbx' gồm rig, mesh và animation, không thêm đuôi Static / Dynamic",
    )
    # Nhân vật: danh sách modifier của lần quét gần nhất + lựa chọn Giữ / Bỏ.
    bpy.types.Scene.geh_char_body = PointerProperty(
        name="Body",
        description=(
            "Object lấy làm chuẩn khi quét modifier. Để trống = tự tìm trong các object đang chọn "
            "(tên có 'body', nhiều modifier nhất)"
        ),
        type=bpy.types.Object,
        poll=lambda self, obj: obj.type == 'MESH',
    )
    bpy.types.Scene.geh_char_body_auto = StringProperty()  # tên body do addon tự nhận, không hiện trên panel
    bpy.types.Scene.geh_char_modifiers = CollectionProperty(type=GEMC_CharModifier)
    bpy.types.Scene.geh_char_backup = BoolProperty(
        name="Cất bản gốc",
        description="Cất bản sao còn đủ modifier vào collection ẩn '{}'".format(CHAR_BACKUP_COLLECTION),
        default=True,
    )


def unregister():
    del bpy.types.Scene.geh_char_backup
    del bpy.types.Scene.geh_char_modifiers
    del bpy.types.Scene.geh_char_body_auto
    del bpy.types.Scene.geh_char_body
    del bpy.types.Scene.geh_export_character
    del bpy.types.Scene.geh_export_name
    for prop in (r[3] for r in ROLES):
        delattr(bpy.types.Scene, prop)
    del bpy.types.Scene.gemc_atlas_dir
    del bpy.types.Scene.gemc_export_dir
    del bpy.types.Material.gemc_force_atlas
    del bpy.types.Scene.gemc_show_tiled
    del bpy.types.Scene.gemc_tiled_checked
    del bpy.types.Scene.gemc_tiled
    del bpy.types.Scene.gemc_fill_material
    del bpy.types.Scene.gemc_missing_checked
    del bpy.types.Scene.gemc_missing_index
    del bpy.types.Scene.gemc_missing
    del bpy.types.Scene.gemc_show_missing
    del bpy.types.Scene.gemc_show_selected
    del bpy.types.Scene.gemc_max_size
    del bpy.types.Scene.gemc_padding
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
