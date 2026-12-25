bl_info = {
    "name": "Game Engine Helper",
    "author": "Assistant",
    "version": (2, 3, 0),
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
# 8. Giao diện có tiếng Việt (câu gốc trong code), Anh, Nhật, Hàn, Trung giản thể và phồn thể.
#    Câu mới hiện cho người dùng: viết tiếng Việt trong T("..."), rồi thêm bản dịch vào TEXTS.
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
        return None, T("không tìm thấy channel Ucupaint '{}'", link.from_socket.name)

    bt = yp.bake_targets.get(ch.bake_target_name)
    node = tree.nodes.get(bt.baked_node) if bt else None
    if node is None or node.type != 'TEX_IMAGE' or node.image is None:
        return None, T("channel Ucupaint '{}' chưa bake", ch.name)

    subs = (bt.r, bt.g, bt.b, bt.a)
    if ch.type == 'VALUE':
        for i, sub in enumerate(subs):
            if sub.channel_name == ch.name:
                return ("image", node.image.name, ((i, sub.invert_value),)), None
        return None, T("không đọc được bake target của '{}'", ch.name)

    # Channel RGB / NORMAL: tìm kênh ảnh chứa từng kênh con 0, 1, 2.
    comps = []
    for j in range(3):
        found = next(
            ((i, sub.invert_value) for i, sub in enumerate(subs)
             if sub.channel_name == ch.name and sub.subchannel_index == str(j)),
            None,
        )
        if found is None:
            return None, T("không đọc được bake target của '{}'", ch.name)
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

    return None, T("'{}' nối từ node '{}' (không hỗ trợ)", socket.name, node.name)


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
            return T("Mapping {} nối node", inp.name)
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
        return None, T("không dùng node"), []

    outputs = [n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL']
    if not outputs:
        return None, T("không có Material Output"), []
    # Ưu tiên output đang active (cái Blender thực sự dùng).
    output = next((n for n in outputs if n.is_active_output), outputs[0])

    link = _incoming_link(output.inputs["Surface"])
    if link is None or link.from_node.type != 'BSDF_PRINCIPLED':
        return None, T("Surface không nối từ Principled BSDF"), []
    bsdf = link.from_node

    sources = {"mapping": None}
    warnings = []
    for key, socket_name, kind in MAPS:
        socket = bsdf.inputs[socket_name]
        src, err = _resolve_socket(socket, kind)
        if key == "base":
            if src is None or src[0] != "image":
                return None, err or T("Base Color không phải ảnh"), []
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


# ---------- Ngôn ngữ ----------
# Câu gốc trong code là tiếng Việt. TEXTS (ở cuối file) chứa bản dịch theo đúng thứ tự LANGUAGES.

LANGUAGES = ('EN', 'JA', 'KO', 'ZH', 'ZT')


def language():
    addon = bpy.context.preferences.addons.get(__name__)
    return addon.preferences.language if addon and addon.preferences else 'VI'


def T(text, *args):
    """Câu theo ngôn ngữ đang chọn, điền args vào các chỗ {}. Chưa có bản dịch -> giữ tiếng Việt."""
    lang = language()
    if lang in LANGUAGES and text in TEXTS:
        text = TEXTS[text][LANGUAGES.index(lang)]
    return text.format(*args) if args else text


def relocalize():
    """Đăng ký lại các ô thiết lập để tên và chú thích đổi ngôn ngữ. Giá trị trong file vẫn giữ nguyên."""
    unregister_props()
    register_props()
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()


def _language_changed(self, context):
    # Đợi Blender xử lý xong ô Ngôn ngữ rồi mới đăng ký lại.
    if not bpy.app.timers.is_registered(relocalize):
        bpy.app.timers.register(relocalize, first_interval=0.0)


class GEMC_AP_preferences(bpy.types.AddonPreferences):
    bl_idname = __name__

    # Lưu trong Preferences nên dùng chung cho mọi file .blend.
    language: EnumProperty(
        name="Language / Ngôn ngữ", default='VI', update=_language_changed,
        items=(
            ('EN', "English", "Show Game Engine Helper in English"),
            ('VI', "Tiếng Việt", "Hiện Game Engine Helper bằng tiếng Việt"),
            ('JA', "日本語", "Game Engine Helperを日本語で表示します"),
            ('KO', "한국어", "Game Engine Helper를 한국어로 표시합니다"),
            ('ZH', "简体中文", "以简体中文显示Game Engine Helper"),
            ('ZT', "繁體中文", "以繁體中文顯示Game Engine Helper"),
        ),
    )

    def draw(self, context):
        self.layout.row().prop(self, "language", expand=True)


class Described:
    """Chú thích của nút = bl_description theo ngôn ngữ đang chọn."""

    @classmethod
    def description(cls, context, properties):
        return T(cls.bl_description)


# ---------- Operator ----------

class GEMC_OT_combine(Described, bpy.types.Operator):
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
            self.report({'ERROR'}, T("Chưa chọn object mesh nào"))
            return {'CANCELLED'}
        valid = [m.name for m in collect_materials(objects) if analyze_material(m)[0]]
        if not valid:
            self.report({'ERROR'}, T("Không có material hợp lệ (Image/Ucupaint baked -> Principled -> Output)"))
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')  # đọc UV phải ở Object Mode
        if update_tiled(context.scene, objects).issuperset(valid):
            self.report({'ERROR'}, T("Mọi material hợp lệ đều có texture lặp, không có gì để gộp (xem danh sách trên panel)"))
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
            self.report({'ERROR'}, T("Chưa nhập tên file atlas"))
            return {'CANCELLED'}
        if not os.path.isdir(directory):
            self.report({'ERROR'}, T("Thư mục lưu atlas không tồn tại: {}", directory))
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
                warnings.append(T("{}: không có UV map, bỏ qua object", obj.name))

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
                    sources, reason = None, T("ảnh Base Color không có dữ liệu (mất file?)")
            if sources is None:
                skipped.append("{} ({})".format(mat.name, reason))
                continue
            warnings.extend(warns)
            key = tuple(sources[k] for k, _, _ in MAPS)
            tiles.setdefault(key, []).append(mat.name)

        if not tiles:
            self.report({'ERROR'}, T("Không có material hợp lệ để gộp ({} material có texture lặp)", len(tiled)))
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
            self.report({'ERROR'}, T("Không xếp vừa trong atlas {0}x{0}, hãy tăng Max Atlas Size", max_size))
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
            warnings.append(T("{} UV nằm ngoài 0..1 -> sẽ lấn sang ô khác trong atlas", out_of_range))
        for line in skipped:
            print(T("[GE Material Combiner] Bỏ qua:"), line)
        for name in sorted(tiled):
            print(T("[GE Material Combiner] Texture lặp, không gộp:"), name)
        for line in warnings:
            print(T("[GE Material Combiner] Cảnh báo:"), line)

        msg = T("Gộp {} material -> {}.png ({}x{})", len(transforms), base_name, width, height)
        if transparent_tiles:
            msg += T(" | Atlas có alpha: {} ô trong suốt", transparent_tiles)
        if tiled:
            msg += T(" | Không gộp {} material texture lặp", len(tiled))
        if skipped:
            msg += T(" | Bỏ qua {} material", len(skipped))
        if warnings:
            msg += T(" | {} cảnh báo (xem System Console)", len(warnings))
        self.report({'WARNING'} if warnings else {'INFO'}, msg)
        return {'FINISHED'}


class GEMC_OT_detect_all(Described, bpy.types.Operator):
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
            self.report({'WARNING'}, T("Không tìm thấy object nào có material hợp lệ"))
            return {'CANCELLED'}

        context.view_layer.objects.active = found[0]
        tiled = update_tiled(context.scene, found)
        self.report({'INFO'}, T("Đã chọn {} object có material hợp lệ | {} material texture lặp sẽ không gộp",
            len(found), len(tiled)))
        return {'FINISHED'}


class GEMC_TiledItem(bpy.types.PropertyGroup):
    name: StringProperty()     # tên material có texture lặp
    reason: StringProperty()   # khoảng UV hoặc node Mapping gây lặp
    objects: StringProperty()  # tên các object gây ra, mỗi dòng 1 tên


class GEMC_OT_check_tiled(Described, bpy.types.Operator):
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
            self.report({'ERROR'}, T("Chưa chọn object mesh nào"))
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')  # đọc UV phải ở Object Mode
        update_tiled(context.scene, objects)
        self.report({'INFO'}, T("{} material có texture lặp", len(context.scene.gemc_tiled)))
        return {'FINISHED'}


class GEMC_OT_select_tiled(Described, bpy.types.Operator):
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
            self.report({'WARNING'}, T("Không chọn được: object đang ẩn hoặc đã xóa/đổi tên"))
            return {'CANCELLED'}
        for obj in context.view_layer.objects:
            obj.select_set(obj in visible)
        context.view_layer.objects.active = visible[0]
        return {'FINISHED'}


class GEMC_OT_mark_two_sided(Described, bpy.types.Operator):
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
        self.report({'INFO'}, T("{} {} object", T("Đánh dấu 2 mặt") if self.value else T("Bỏ đánh dấu"), len(objects)))
        return {'FINISHED'}


class GEMC_OT_split_two_sided(Described, bpy.types.Operator):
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
                self.report({'INFO'}, T("Đã tách sẵn rồi ({} slot), không có gì cần đổi", already))
            else:
                self.report({'WARNING'}, T("Không có object 2 mặt nào đang dùng material atlas (đã Combine chưa?)"))
            return {'CANCELLED'}
        self.report({'INFO'}, T("Đổi {} slot | Material 2 mặt: {}",
            changed, ", ".join(m.name for m in two_sided_mats.values()) or T("không")))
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


class GEMC_OT_check_missing(Described, bpy.types.Operator):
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
        self.report({'INFO'}, T("{} / {} mesh {} chưa có mat",
            len(missing), len(objects), T("đang chọn") if selected else T("trong view layer")))
        return {'FINISHED'}


class GEMC_OT_select_missing(Described, bpy.types.Operator):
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
            self.report({'WARNING'}, T("Không chọn được: object đang ẩn, đã xóa/đổi tên hoặc đã có mat"))
            return {'CANCELLED'}
        for obj in context.view_layer.objects:
            obj.select_set(False)
        for obj in visible:
            obj.select_set(True)
        context.view_layer.objects.active = visible[0]
        self.report({'INFO'}, T("Đã chọn {} object ({} đang ẩn)",
            len(visible), len(targets) - len(visible)))
        return {'FINISHED'}


class GEMC_OT_assign_missing(Described, bpy.types.Operator):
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
            self.report({'WARNING'}, T("Đã gán '{}' cho {} object, còn {} object không sửa được (link từ file khác)",
                mat.name, done, len(remaining)))
        else:
            self.report({'INFO'}, T("Đã gán '{}' cho {} object", mat.name, done))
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


class GEMC_OT_pick_export_dir(Described, bpy.types.Operator):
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


class GEMC_OT_set_export_dir(Described, bpy.types.Operator):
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
            self.report({'ERROR'}, T("Chưa chọn thư mục xuất và file này chưa Combine (không có thư mục atlas)"))
            return {'CANCELLED'}
        if not os.path.isdir(folder):
            self.report({'ERROR'}, T("Thư mục không tồn tại: {}", folder))
            return {'CANCELLED'}

        # Exporter chưa đặt tên file -> lấy tên collection.
        targets = [
            (exp, bpy.path.basename(exp.filepath) or bpy.path.clean_name(coll.name) + ".fbx")
            for coll, exp in fbx_exporters()
        ]
        if not targets:
            self.report({'ERROR'}, T("File này không có Collection Exporter FBX nào"))
            return {'CANCELLED'}
        names = [name.lower() for _, name in targets]
        if len(set(names)) < len(names):
            # Trước đó nằm khác thư mục; dồn về 1 chỗ thì file này sẽ đè lên file kia.
            self.report({'ERROR'}, T("Có 2 bộ xuất trùng tên file, hãy đổi tên trước để không ghi đè nhau"))
            return {'CANCELLED'}

        for exp, name in targets:
            exp.filepath = os.path.join(folder, name)
        self.report({'INFO'}, T("Đã đổi {} bộ xuất FBX sang {}", len(targets), folder))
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


class GEMC_OT_mark_role(Described, bpy.types.Operator):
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
            self.report({'INFO'}, T("Bỏ phân loại {} object, trả về collection cũ {} object",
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
        self.report({'INFO'}, T("Mark {} {} object (+{} object con) -> collection '{}'",
            ROLE_INFO[self.role][1], len(selected), len(moved) - len(selected), target.name))
        return {'FINISHED'}


class GEMC_OT_select_role(Described, bpy.types.Operator):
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
            self.report({'WARNING'}, T("Không có object {} nào đang hiện", ROLE_INFO[self.role][1]))
            return {'CANCELLED'}
        for obj in context.view_layer.objects:
            obj.select_set(obj in visible)
        context.view_layer.objects.active = visible[0]
        self.report({'INFO'}, T("Đã chọn {} object ({} đang ẩn)", len(visible), len(found) - len(visible)))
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


class GEMC_OT_export_roles(Described, bpy.types.Operator):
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
            self.report({'ERROR'}, T("Chưa chọn thư mục xuất (và file chưa Combine nên không có thư mục atlas)"))
            return {'CANCELLED'}
        if not os.path.isdir(folder):
            self.report({'ERROR'}, T("Thư mục không tồn tại: {}", folder))
            return {'CANCELLED'}

        groups = role_objects(scene)
        if not any(groups.values()):
            self.report({'ERROR'}, T("Chưa có object nào được phân loại Static / Dynamic / Prefab"))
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
            self.report({'WARNING'}, T("Có Prefab trùng tên file, file sau sẽ đè file trước"))
        for ob, name in zip(groups['PREFAB'], names):
            _export_prefab(ob, os.path.join(folder, PREFAB_FOLDER, name + ".fbx"))

        materials = {s.material for role in ROLE_INFO for ob in groups[role]
                     for s in ob.material_slots if s.material}
        msg = T("Xuất vào {}: Static {} obj, Dynamic {} obj, Prefab {} file",
            folder, len(groups['STATIC']), len(groups['DYNAMIC']), len(groups['PREFAB']))
        if materials and not any(m.get(ATLAS_PROP) for m in materials):
            # File gốc còn material Ucupaint riêng lẻ; bản cho Unity nên dùng material đã gộp atlas.
            self.report({'WARNING'}, msg + T(" | Chưa có material atlas nào (chưa Combine?)"))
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


_choice_cache = {}


def _choice_items(self, context):
    # Blender không giữ chuỗi của danh sách động -> phải cất lại, nếu không chữ sẽ bị lỗi.
    lang = language()
    if lang not in _choice_cache:
        _choice_cache[lang] = (
            ('KEEP', T("Giữ"), T("Apply vào mesh, vẫn còn shape key (riêng Armature được giữ nguyên để rig chạy)"), 0),
            ('DROP', T("Bỏ"), T("Xóa modifier, không apply"), 1),
        )
    return _choice_cache[lang]


class GEMC_CharModifier(bpy.types.PropertyGroup):
    # name (có sẵn) = tên modifier. Modifier cùng tên + cùng loại trên các object dùng chung 1 lựa chọn.
    mod_type: StringProperty()
    render_only: BoolProperty()  # viewport tắt, chỉ bật render
    level: IntProperty(default=-1)  # cấp Subdivision, -1 = không phải Subdivision
    on_body: BoolProperty()
    choice: EnumProperty(name="Lựa chọn", items=_choice_items)  # mặc định = mục đầu (Giữ)


class GEMC_OT_scan_modifiers(Described, bpy.types.Operator):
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
            self.report({'WARNING'}, T("Các object đang chọn không có modifier nào đang bật"))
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
                item.level = mod.levels
            elif not mod.show_viewport:
                item.render_only = True
        self.report({'INFO'}, T("Chuẩn: {}. {} modifier trên {} object",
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
                raise ValueError(T("{}: shape key '{}' làm số đỉnh thay đổi sau modifier "
                                 "(thường do Mirror Merge, Weld hoặc Decimate)", obj.name, key.name))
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
    coll = bpy.data.collections.get(T(CHAR_BACKUP_COLLECTION))
    if coll is None:
        coll = bpy.data.collections.new(T(CHAR_BACKUP_COLLECTION))
    if coll not in scene.collection.children_recursive:
        scene.collection.children.link(coll)
    coll.hide_viewport = coll.hide_render = True
    return coll


class GEMC_OT_apply_modifiers(Described, bpy.types.Operator):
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
            self.report({'WARNING'}, T("Các object đang chọn không có modifier nào đang bật"))
            return {'CANCELLED'}
        for obj in objects:
            for mod in enabled_modifiers(obj):
                if (mod.type, mod.name) not in choices:
                    self.report({'ERROR'}, T("{}: modifier '{}' chưa có trong danh sách, hãy Quét lại",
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
        self.report({'INFO'}, T("Đã apply {} object, giữ {} shape key", len(results), n_keys))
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


class GEMC_OT_export_character(Described, bpy.types.Operator):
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
            self.report({'ERROR'}, T("Chưa chọn thư mục xuất, hoặc thư mục không tồn tại: {}", folder))
            return {'CANCELLED'}
        rig = character_rig(context)
        meshes = rig_meshes(scene, rig) if rig is not None else []
        if not meshes:
            self.report({'ERROR'}, T("Chưa thấy nhân vật: hãy chọn rig hoặc 1 mesh của nhân vật"))
            return {'CANCELLED'}
        # FBX của Blender bỏ qua modifier trên mesh có shape key, còn mesh khác thì vẫn apply
        # -> các phần sẽ không khớp nhau, nên phải apply ở panel Nhân vật trước.
        pending = [o.name for o in meshes if any(m.type != 'ARMATURE' for m in enabled_modifiers(o))]
        if pending:
            self.report({'ERROR'}, T("Còn modifier chưa apply ở panel Nhân vật: {}", ", ".join(pending)))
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
        self.report({'INFO'}, T("Đã xuất {}: {} + {} mesh", path, rig.name, len(meshes)))
        return {'FINISHED'}


# ---------- Panel ----------

# Nội dung nút ? của từng panel / từng mục.
HELP = {
    "language": "Chọn ngôn ngữ cho nút, chú thích và thông báo của addon",
    "environment": (
        "Chuẩn bị phòng, đồ đạc và cảnh vật trước khi đưa sang Unity.\n"
        "Gồm gộp atlas, mark 2 mặt, kiểm tra texture lặp, gán material còn thiếu và phân loại object"
    ),
    "atlas": (
        "Gộp nhiều material thành một ảnh atlas và một material, để Unity vẽ nhẹ hơn.\n"
        "Chọn các mesh rồi bấm Combine Materials và chọn nơi lưu ảnh.\n"
        "Material có texture lặp được giữ nguyên, không gộp"
    ),
    "two_sided": (
        "Dành cho mesh mỏng cần thấy cả hai mặt, như rèm hoặc lá cây.\n"
        "Mark các mesh đó, Combine, rồi bấm Split Two-Sided để tách chúng sang material 2 mặt"
    ),
    "tiled": (
        "Tìm material có texture lặp, vì chúng không nằm được trong atlas.\n"
        "Chọn các mesh rồi bấm Kiểm tra texture lặp. Bấm tên object để chọn nó, hoặc bật Ép gộp để vẫn đưa vào atlas"
    ),
    "missing": (
        "Tìm mesh chưa có material và gán cho chúng một material.\n"
        "Bấm Kiểm tra obj thiếu mat, chọn material ở ô Mat rồi bấm Gán mat"
    ),
    "roles": (
        "Chia object để xuất FBX.\n"
        "Static: đứng yên, như tường và sàn. Dynamic: có thể di chuyển, như cửa. Prefab: món dùng lại nhiều lần, mỗi món một file.\n"
        "Object được chuyển vào collection cùng tên"
    ),
    "character": (
        "Apply modifier cho nhân vật mà vẫn giữ shape key.\n"
        "Chọn các mesh rồi bấm Quét modifier, chọn Giữ hoặc Bỏ cho từng modifier, sau đó bấm Apply.\n"
        "Armature chọn Giữ thì không bị apply, để rig vẫn chạy"
    ),
    "export": (
        "Chọn thư mục rồi xuất FBX cho Unity.\n"
        "Tích Là nhân vật: một file gồm rig, mesh và animation.\n"
        "Không tích: xuất theo Static / Dynamic / Prefab đã phân loại"
    ),
}


class GEMC_OT_help(bpy.types.Operator):
    bl_idname = "gemc.help"
    bl_label = "Help"
    bl_options = {'INTERNAL'}

    topic: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        return T(HELP[properties.topic])

    def execute(self, context):
        lines = T(HELP[self.topic]).split("\n")

        def draw(menu, context):
            for line in lines:
                menu.layout.label(text=line)
        context.window_manager.popup_menu(draw, title="Game Engine Helper", icon='QUESTION')
        return {'FINISHED'}


def _help_button(layout, topic):
    layout.operator(GEMC_OT_help.bl_idname, text="", icon='QUESTION', emboss=False).topic = topic


def _section(layout, idname, title, icon, topic, default_closed=False):
    """Mục gập được (Blender tự nhớ trạng thái mở/đóng). Trả về body, None nếu đang đóng."""
    header, body = layout.panel(idname, default_closed=default_closed)
    header.label(text=title, icon=icon)
    _help_button(header, topic)
    return body


# Tab GE Helper có 4 panel: Ngôn ngữ, Môi trường, Nhân vật, Export.
# Blender nhớ vị trí từng panel trong file theo bl_idname, nên đổi thứ tự mặc định thì phải đổi cả
# số trong bl_idname, nếu không file cũ vẫn giữ thứ tự cũ.

class GEPanel:
    bl_label = ""  # tiêu đề vẽ ở draw_header để đổi được ngôn ngữ
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "GE Helper"
    title = ""
    topic = ""

    def draw_header(self, context):
        self.layout.label(text=T(self.title))

    def draw_header_preset(self, context):
        # Dấu ? ở góc phải tiêu đề, vẫn thấy khi panel đang thu gọn.
        _help_button(self.layout, self.topic)


class GEMC_PT_language(GEPanel, bpy.types.Panel):
    bl_idname = "GEMC_PT_0_language"
    bl_order = 0
    title = "Ngôn ngữ"
    topic = "language"

    def draw(self, context):
        self.layout.prop(context.preferences.addons[__name__].preferences, "language", text="", icon='WORLD')


class GEMC_PT_panel(GEPanel, bpy.types.Panel):
    bl_idname = "GEMC_PT_1_environment"
    bl_order = 1
    title = "Môi trường"
    topic = "environment"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        objects = selected_mesh_objects(context)
        tiled_names = {
            item.name for item in scene.gemc_tiled
            if item.name in bpy.data.materials and not bpy.data.materials[item.name].gemc_force_atlas
        }

        body = _section(layout, "geh_atlas", T("Gộp Atlas"), 'IMAGE_DATA', "atlas")
        if body:
            self.draw_atlas(body, scene, objects, tiled_names)
        body = _section(layout, "geh_two_sided", T("Mark 2 Mặt"), 'MOD_SOLIDIFY', "two_sided")
        if body:
            self.draw_two_sided(body, objects)
        body = _section(layout, "geh_tiled", T("Texture lặp"), 'TEXTURE', "tiled")
        if body:
            self.draw_tiled(body, scene)
        body = _section(layout, "geh_missing", T("Gán mat cho các obj này"), 'MATERIAL', "missing")
        if body:
            self.draw_missing(body, scene)
        body = _section(layout, "geh_roles", T("Phân loại Static / Dynamic / Prefab"), 'OUTLINER_COLLECTION', "roles")
        if body:
            self.draw_roles(body, context)

    def draw_atlas(self, layout, scene, objects, tiled_names):
        col = layout.column(align=True)
        col.prop(scene, "gemc_max_size")
        col.prop(scene, "gemc_padding")

        layout.operator(GEMC_OT_detect_all.bl_idname, text=T(GEMC_OT_detect_all.bl_label), icon='VIEWZOOM')

        row = layout.row()
        row.scale_y = 1.5
        row.operator(GEMC_OT_combine.bl_idname, text=T(GEMC_OT_combine.bl_label), icon='IMAGE_DATA')

        # Xem trước material nào được gộp / bị bỏ qua.
        box = layout.box()
        # Bấm vào tiêu đề để ẩn/hiện danh sách; đang ẩn thì không cần phân tích material.
        show = scene.gemc_show_selected
        box.prop(scene, "gemc_show_selected", text=T("Đang chọn: {} mesh", len(objects)),
                 icon='TRIA_DOWN' if show else 'TRIA_RIGHT', emboss=False)
        for mat in collect_materials(objects) if show else ():
            sources, reason, _ = analyze_material(mat)
            if mat.name in tiled_names:
                box.label(text=T("{} — texture lặp", mat.name), icon='X')
            elif sources is not None:
                box.label(text=mat.name, icon='CHECKMARK')
            else:
                box.label(text="{} — {}".format(mat.name, reason), icon='X')

    def draw_two_sided(self, layout, objects):
        # Tách atlas 1 mặt / 2 mặt (chạy sau Combine). Độc lập với phân loại Static/Dynamic/Prefab.
        n_two = sum(1 for o in objects if o.get(TWO_SIDED_PROP))
        col = layout.column(align=True)
        row = col.row(align=True)
        row.operator(GEMC_OT_mark_two_sided.bl_idname, text=T("Mark 2 Mặt")).value = True
        row.operator(GEMC_OT_mark_two_sided.bl_idname, text=T("Bỏ Mark")).value = False
        col.operator(GEMC_OT_split_two_sided.bl_idname, text=T(GEMC_OT_split_two_sided.bl_label), icon='MOD_SOLIDIFY')
        col.label(text=T("Đánh dấu 2 mặt: {} / {} mesh", n_two, len(objects)))

    def draw_roles(self, layout, context):
        scene = context.scene
        col = layout.column(align=True)
        row = col.row(align=True)
        for role, label, icon, _, _ in ROLES:
            row.operator(GEMC_OT_mark_role.bl_idname, text=label, icon=icon).role = role
        col.operator(GEMC_OT_mark_role.bl_idname, text=T("Bỏ phân loại"), icon='X').role = 'NONE'

        counts = {role: 0 for role in ROLE_INFO}
        for ob in scene.objects:
            role = effective_role(ob)
            if role:
                counts[role] += 1
        box = layout.box()
        for role, label, icon, prop, _ in ROLES:
            row = box.row(align=True)
            row.label(text="{}: {} obj".format(label, counts[role]), icon=icon)
            row.operator(GEMC_OT_select_role.bl_idname, text=T("Chọn"), icon='RESTRICT_SELECT_OFF').role = role
        active = context.active_object
        if active is not None:
            role = effective_role(active)
            own = active.get(ROLE_PROP) in ROLE_INFO
            box.label(text="{}: {}".format(active.name, (ROLE_INFO[role][1] + ("" if own else T(" (theo cha)")))
                                           if role else T("chưa phân loại")))

        # Tên collection cho từng vai trò (đổi được, vd "Room Static" của file có sẵn).
        sub = layout.column(align=True)
        sub.label(text=T("Tên collection:"))
        for role, label, _, prop, _ in ROLES:
            sub.prop(scene, prop, text=label)

    def draw_tiled(self, layout, scene):
        # Material có texture lặp: không gộp, trừ khi bật "Ép gộp".
        # Đọc kết quả đã lưu (không xét UV ở đây vì panel vẽ lại liên tục, sẽ giật).
        box = layout
        box.operator(GEMC_OT_check_tiled.bl_idname, text=T(GEMC_OT_check_tiled.bl_label), icon='VIEWZOOM')
        if scene.gemc_tiled_checked:
            # Bấm vào tiêu đề để ẩn/hiện danh sách material lặp.
            box.prop(scene, "gemc_show_tiled", text=T("Texture lặp: {} mat", len(scene.gemc_tiled)),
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
        box.operator(GEMC_OT_check_missing.bl_idname, text=T(GEMC_OT_check_missing.bl_label), icon='VIEWZOOM')
        if scene.gemc_missing_checked:
            # Bấm vào tiêu đề để ẩn/hiện danh sách object thiếu mat.
            box.prop(scene, "gemc_show_missing", text=T("Thiếu mat: {} obj", len(scene.gemc_missing)),
                     icon='TRIA_DOWN' if scene.gemc_show_missing else 'TRIA_RIGHT', emboss=False)
        if scene.gemc_missing and scene.gemc_show_missing:
            box.template_list("GEMC_UL_missing", "", scene, "gemc_missing",
                              scene, "gemc_missing_index", rows=3, maxrows=10)
        if scene.gemc_missing:
            box.operator(GEMC_OT_select_missing.bl_idname, text=T(GEMC_OT_select_missing.bl_label), icon='RESTRICT_SELECT_OFF')
        box.prop(scene, "gemc_fill_material", text="Mat")
        box.operator(GEMC_OT_assign_missing.bl_idname, text=T(GEMC_OT_assign_missing.bl_label), icon='CHECKMARK')


class GEMC_PT_character(GEPanel, bpy.types.Panel):
    bl_idname = "GEMC_PT_2_character"
    bl_order = 2
    title = "Nhân vật"
    topic = "character"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        layout.prop(scene, "geh_char_body", text="Body")
        layout.operator(GEMC_OT_scan_modifiers.bl_idname, text=T(GEMC_OT_scan_modifiers.bl_label), icon='VIEWZOOM')
        items = scene.geh_char_modifiers
        if not items:
            return
        for on_body, title in ((True, T("Modifier của body:")), (False, T("Chỉ có trên object khác:"))):
            group = [i for i in items if i.on_body == on_body]
            if not group:
                continue
            col = layout.box().column(align=True)
            col.label(text=title)
            for item in group:
                split = col.split(factor=0.6)
                info = ""
                if item.mod_type == 'ARMATURE' and item.choice == 'KEEP':
                    info = T("giữ cho rig")
                elif item.level >= 0:
                    info = T("cấp {}", item.level)
                elif item.render_only:
                    info = T("chỉ bật render")
                split.label(text="{} ({})".format(item.name, info) if info else item.name)
                split.row(align=True).prop(item, "choice", expand=True)
        layout.prop(scene, "geh_char_backup")
        row = layout.row()
        row.scale_y = 1.3
        row.operator(GEMC_OT_apply_modifiers.bl_idname, text=T(GEMC_OT_apply_modifiers.bl_label), icon='CHECKMARK')


class GEMC_PT_export(GEPanel, bpy.types.Panel):
    bl_idname = "GEMC_PT_3_export"
    bl_order = 3
    title = "Export"
    topic = "export"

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
            box.label(text=T("Trống: dùng thư mục atlas") if folder else T("Trống: chưa có thư mục atlas"))
        box.operator(GEMC_OT_set_export_dir.bl_idname, text=T(GEMC_OT_set_export_dir.bl_label), icon='CHECKMARK')
        for coll, exp in fbx_exporters():
            path = os.path.normpath(bpy.path.abspath(exp.filepath)) if exp.filepath else ""
            current = os.path.dirname(path)
            same = bool(folder) and os.path.normcase(current) == os.path.normcase(folder)
            col = box.column(align=True)
            # Dấu tick = đang trỏ đúng thư mục xuất ở trên.
            col.label(text="{}: {}".format(coll.name, os.path.basename(path) or T("chưa đặt")),
                      icon='CHECKMARK' if same else 'ERROR')
            # Panel hẹp nên chỉ hiện 3 cấp thư mục cuối.
            parts = current.split(os.sep)
            col.label(text=current if len(parts) <= 3 else os.sep.join(["..."] + parts[-3:]))

        # Xuất theo phân loại Static / Dynamic / Prefab vào cùng thư mục ở trên.
        box = layout.box()
        box.prop(scene, "geh_export_name", text=T("Tên"))
        box.prop(scene, "geh_export_character")
        base = export_base_name(scene)
        col = box.column(align=True)
        if scene.geh_export_character:
            # Nhân vật: 1 file, không có đuôi Static / Dynamic.
            rig = character_rig(context)
            col.label(text="{}.fbx".format(base))
            col.label(text=T("{} + {} mesh, kèm animation", rig.name, len(rig_meshes(scene, rig)))
                      if rig is not None else T("Chọn rig hoặc 1 mesh của nhân vật"))
            row = box.row()
            row.scale_y = 1.3
            row.operator(GEMC_OT_export_character.bl_idname, text=T(GEMC_OT_export_character.bl_label), icon='EXPORT')
            return
        col.label(text="{} Static.fbx / {} Dynamic.fbx".format(base, base))
        col.label(text=T("{}/<tên món>.fbx (origin giữa đáy)", PREFAB_FOLDER))
        row = box.row()
        row.scale_y = 1.3
        row.operator(GEMC_OT_export_roles.bl_idname, text=T(GEMC_OT_export_roles.bl_label), icon='EXPORT')


# ---------- Bản dịch ----------
# "câu gốc tiếng Việt": (Anh, Nhật, Hàn, Trung giản thể, Trung phồn thể) - cùng thứ tự LANGUAGES.

TEXTS = {
    "Ngôn ngữ": (
        "Language",
        "言語",
        "언어",
        "语言",
        "語言",
    ),
    "Môi trường": (
        "Environment",
        "環境",
        "환경",
        "环境",
        "環境",
    ),
    "Nhân vật": (
        "Character",
        "キャラクター",
        "캐릭터",
        "角色",
        "角色",
    ),
    "Export": (
        "Export",
        "エクスポート",
        "내보내기",
        "导出",
        "匯出",
    ),
    "Gộp Atlas": (
        "Combine Atlas",
        "アトラス結合",
        "아틀라스 합치기",
        "合并图集",
        "合併圖集",
    ),
    "Mark 2 Mặt": (
        "Mark Two-Sided",
        "両面マーク",
        "양면 표시",
        "标记双面",
        "標記雙面",
    ),
    "Bỏ Mark": (
        "Unmark",
        "マーク解除",
        "표시 해제",
        "取消标记",
        "取消標記",
    ),
    "Texture lặp": (
        "Tiling Textures",
        "繰り返しテクスチャ",
        "반복 텍스처",
        "重复纹理",
        "重複紋理",
    ),
    "Gán mat cho các obj này": (
        "Assign Missing Materials",
        "マテリアル未設定に割り当て",
        "빠진 머티리얼 지정",
        "补上缺失材质",
        "補上缺失材質",
    ),
    "Phân loại Static / Dynamic / Prefab": (
        "Sort Static / Dynamic / Prefab",
        "分類 Static / Dynamic / Prefab",
        "분류 Static / Dynamic / Prefab",
        "分类 Static / Dynamic / Prefab",
        "分類 Static / Dynamic / Prefab",
    ),
    "Đang chọn: {} mesh": (
        "Selected: {} meshes",
        "選択中: メッシュ{}個",
        "선택됨: 메시 {}개",
        "已选择: {} 个网格",
        "已選擇: {} 個網格",
    ),
    "{} — texture lặp": (
        "{} — tiling texture",
        "{} — 繰り返しテクスチャ",
        "{} — 반복 텍스처",
        "{} — 重复纹理",
        "{} — 重複紋理",
    ),
    "Đánh dấu 2 mặt: {} / {} mesh": (
        "Marked two-sided: {} / {} meshes",
        "両面マーク: {} / {} メッシュ",
        "양면 표시: 메시 {} / {}개",
        "已标记双面: {} / {} 个网格",
        "已標記雙面: {} / {} 個網格",
    ),
    "Bỏ phân loại": (
        "Clear Sorting",
        "分類を解除",
        "분류 해제",
        "取消分类",
        "取消分類",
    ),
    "Chọn": (
        "Select",
        "選択",
        "선택",
        "选择",
        "選擇",
    ),
    " (theo cha)": (
        " (from parent)",
        " (親に従う)",
        " (부모 따름)",
        " (跟随父级)",
        " (跟隨父級)",
    ),
    "chưa phân loại": (
        "not sorted",
        "未分類",
        "분류 안 됨",
        "未分类",
        "未分類",
    ),
    "Tên collection:": (
        "Collection names:",
        "コレクション名:",
        "컬렉션 이름:",
        "集合名称:",
        "集合名稱:",
    ),
    "Texture lặp: {} mat": (
        "Tiling textures: {} mats",
        "繰り返しテクスチャ: {}個",
        "반복 텍스처: {}개",
        "重复纹理: {} 个材质",
        "重複紋理: {} 個材質",
    ),
    "Thiếu mat: {} obj": (
        "Missing material: {} obj",
        "マテリアルなし: {}個",
        "머티리얼 없음: {}개",
        "缺少材质: {} 个物体",
        "缺少材質: {} 個物體",
    ),
    "Modifier của body:": (
        "Body modifiers:",
        "ボディのモディファイアー:",
        "바디의 모디파이어:",
        "身体的修改器:",
        "身體的修改器:",
    ),
    "Chỉ có trên object khác:": (
        "Only on other objects:",
        "他のオブジェクトのみ:",
        "다른 오브젝트에만 있음:",
        "仅在其他物体上:",
        "僅在其他物體上:",
    ),
    "giữ cho rig": (
        "for the rig",
        "リグ用に残す",
        "리그용",
        "保留给骨架",
        "保留給骨架",
    ),
    "cấp {}": (
        "level {}",
        "レベル{}",
        "레벨 {}",
        "级别 {}",
        "級別 {}",
    ),
    "chỉ bật render": (
        "render only",
        "レンダーのみ",
        "렌더에서만 켜짐",
        "仅渲染启用",
        "僅渲染啟用",
    ),
    "Trống: dùng thư mục atlas": (
        "Empty: uses the atlas folder",
        "空欄: アトラスのフォルダーを使用",
        "비어 있음: 아틀라스 폴더 사용",
        "留空: 使用图集文件夹",
        "留空: 使用圖集資料夾",
    ),
    "Trống: chưa có thư mục atlas": (
        "Empty: no atlas folder yet",
        "空欄: アトラスのフォルダーがまだありません",
        "비어 있음: 아틀라스 폴더가 아직 없음",
        "留空: 还没有图集文件夹",
        "留空: 還沒有圖集資料夾",
    ),
    "chưa đặt": (
        "not set",
        "未設定",
        "설정 안 됨",
        "未设置",
        "未設定",
    ),
    "Tên": (
        "Name",
        "名前",
        "이름",
        "名称",
        "名稱",
    ),
    "{} + {} mesh, kèm animation": (
        "{} + {} meshes, with animation",
        "{} + メッシュ{}個、アニメーション付き",
        "{} + 메시 {}개, 애니메이션 포함",
        "{} + {} 个网格，含动画",
        "{} + {} 個網格，含動畫",
    ),
    "Chọn rig hoặc 1 mesh của nhân vật": (
        "Select the rig or one character mesh",
        "リグかキャラのメッシュを1つ選択",
        "리그나 캐릭터 메시 하나를 선택하세요",
        "请选择骨架或角色的一个网格",
        "請選擇骨架或角色的一個網格",
    ),
    "{}/<tên món>.fbx (origin giữa đáy)": (
        "{}/<item name>.fbx (origin at bottom center)",
        "{}/<アイテム名>.fbx (原点は底面中央)",
        "{}/<아이템 이름>.fbx (원점은 바닥 중앙)",
        "{}/<物件名>.fbx (原点在底部中心)",
        "{}/<物件名>.fbx (原點在底部中心)",
    ),
    "Chọn ngôn ngữ cho nút, chú thích và thông báo của addon": (
        "Choose the language of the add-on's buttons, tooltips and messages",
        "アドオンのボタン、ツールチップ、メッセージの言語を選びます",
        "애드온의 버튼, 툴팁, 메시지 언어를 선택합니다",
        "选择插件按钮、提示和消息的语言",
        "選擇外掛按鈕、提示和訊息的語言",
    ),
    "Chuẩn bị phòng, đồ đạc và cảnh vật trước khi đưa sang Unity.\nGồm gộp atlas, mark 2 mặt, kiểm tra texture lặp, gán material còn thiếu và phân loại object": (
        "Prepare rooms, props and scenery before moving them to Unity.\nCombine atlases, mark two-sided meshes, check tiling textures, fill in missing materials and sort objects",
        "部屋、小物、背景をUnityに持っていく前の準備をします。\nアトラス結合、両面マーク、繰り返しテクスチャの確認、未設定マテリアルの割り当て、オブジェクトの分類ができます",
        "방, 소품, 배경을 Unity로 옮기기 전에 준비합니다.\n아틀라스 합치기, 양면 표시, 반복 텍스처 확인, 빠진 머티리얼 지정, 오브젝트 분류를 할 수 있습니다",
        "在导入 Unity 之前准备房间、道具和场景。\n包括合并图集、标记双面、检查重复纹理、补上缺失材质以及对物体分类",
        "在匯入 Unity 之前準備房間、道具和場景。\n包括合併圖集、標記雙面、檢查重複紋理、補上缺失材質以及對物體分類",
    ),
    "Gộp nhiều material thành một ảnh atlas và một material, để Unity vẽ nhẹ hơn.\nChọn các mesh rồi bấm Combine Materials và chọn nơi lưu ảnh.\nMaterial có texture lặp được giữ nguyên, không gộp": (
        "Merge many materials into one atlas image and one material, so Unity draws them faster.\nSelect the meshes, click Combine Materials and choose where to save the image.\nMaterials with tiling textures are left as they are",
        "複数のマテリアルを1枚のアトラス画像と1つのマテリアルにまとめ、Unityの描画を軽くします。\nメッシュを選んで「マテリアルを結合」を押し、画像の保存先を選びます。\n繰り返しテクスチャのマテリアルは結合せず、そのまま残します",
        "여러 머티리얼을 아틀라스 이미지 한 장과 머티리얼 하나로 합쳐 Unity에서 더 가볍게 그립니다.\n메시를 선택하고 '머티리얼 합치기'를 누른 뒤 이미지 저장 위치를 고르세요.\n반복 텍스처를 쓰는 머티리얼은 합치지 않고 그대로 둡니다",
        "将多个材质合并为一张图集和一个材质，让 Unity 绘制更轻量。\n选择网格，点击“合并材质”，然后选择图片保存位置。\n带重复纹理的材质保持不变，不会合并",
        "將多個材質合併為一張圖集和一個材質，讓 Unity 繪製更輕量。\n選擇網格，點擊「合併材質」，然後選擇圖片儲存位置。\n帶重複紋理的材質保持不變，不會合併",
    ),
    "Dành cho mesh mỏng cần thấy cả hai mặt, như rèm hoặc lá cây.\nMark các mesh đó, Combine, rồi bấm Split Two-Sided để tách chúng sang material 2 mặt": (
        "For thin meshes that must be visible from both sides, such as curtains or leaves.\nMark them, combine, then click Split Two-Sided to move them to a two-sided material",
        "カーテンや葉など、両面が見える必要のある薄いメッシュ用です。\nマークして結合したあと「両面を分離」を押すと、両面用マテリアルに分かれます",
        "커튼이나 나뭇잎처럼 양쪽 면이 모두 보여야 하는 얇은 메시용입니다.\n메시를 표시하고 합친 다음 '양면 분리'를 누르면 양면 머티리얼로 나뉩니다",
        "用于需要两面都可见的薄网格，例如窗帘或树叶。\n先标记这些网格，合并后点击“拆分双面”，将它们移到双面材质",
        "用於需要兩面都可見的薄網格，例如窗簾或樹葉。\n先標記這些網格，合併後點擊「拆分雙面」，將它們移到雙面材質",
    ),
    "Tìm material có texture lặp, vì chúng không nằm được trong atlas.\nChọn các mesh rồi bấm Kiểm tra texture lặp. Bấm tên object để chọn nó, hoặc bật Ép gộp để vẫn đưa vào atlas": (
        "Find materials with tiling textures, because they do not fit in an atlas.\nSelect the meshes and click Check Tiling Textures. Click an object name to select it, or turn on Force Combine to put it in the atlas anyway",
        "アトラスに入れられない、繰り返しテクスチャのマテリアルを探します。\nメッシュを選んで「繰り返しテクスチャを確認」を押します。オブジェクト名を押すと選択でき、「強制結合」をオンにするとそのままアトラスに入れます",
        "아틀라스에 넣을 수 없는 반복 텍스처 머티리얼을 찾습니다.\n메시를 선택하고 '반복 텍스처 확인'을 누르세요. 오브젝트 이름을 누르면 선택되고, '강제 합치기'를 켜면 그대로 아틀라스에 넣습니다",
        "查找带重复纹理的材质，因为它们无法放入图集。\n选择网格后点击“检查重复纹理”。点击物体名称可选中它，或启用“强制合并”仍将其放入图集",
        "尋找帶重複紋理的材質，因為它們無法放入圖集。\n選擇網格後點擊「檢查重複紋理」。點擊物體名稱可選中它，或啟用「強制合併」仍將其放入圖集",
    ),
    "Tìm mesh chưa có material và gán cho chúng một material.\nBấm Kiểm tra obj thiếu mat, chọn material ở ô Mat rồi bấm Gán mat": (
        "Find meshes without a material and give them one.\nClick Check Missing Materials, pick a material in Mat, then click Assign Material",
        "マテリアルのないメッシュを探して割り当てます。\n「マテリアルなしを確認」を押し、Mat欄でマテリアルを選んで「マテリアルを割り当て」を押します",
        "머티리얼이 없는 메시를 찾아 지정합니다.\n'머티리얼 없는 오브젝트 확인'을 누르고 Mat 칸에서 머티리얼을 고른 뒤 '머티리얼 지정'을 누르세요",
        "查找没有材质的网格并为其指定材质。\n点击“检查缺失材质”，在 Mat 栏选择材质，然后点击“指定材质”",
        "尋找沒有材質的網格並為其指定材質。\n點擊「檢查缺失材質」，在 Mat 欄選擇材質，然後點擊「指定材質」",
    ),
    "Chia object để xuất FBX.\nStatic: đứng yên, như tường và sàn. Dynamic: có thể di chuyển, như cửa. Prefab: món dùng lại nhiều lần, mỗi món một file.\nObject được chuyển vào collection cùng tên": (
        "Sort objects for FBX export.\nStatic: never moves, such as walls and floors. Dynamic: can move, such as doors. Prefab: reused items, one file each.\nObjects are moved to the collection of the same name",
        "FBXエクスポート用にオブジェクトを分けます。\nStatic: 壁や床など動かないもの。Dynamic: ドアなど動くもの。Prefab: 何度も使うもので、1つずつ別ファイルになります。\nオブジェクトは同じ名前のコレクションに移動します",
        "FBX 내보내기를 위해 오브젝트를 나눕니다.\nStatic: 벽, 바닥처럼 움직이지 않는 것. Dynamic: 문처럼 움직일 수 있는 것. Prefab: 여러 번 쓰는 아이템으로, 하나씩 별도 파일이 됩니다.\n오브젝트는 같은 이름의 컬렉션으로 옮겨집니다",
        "为 FBX 导出对物体分类。\nStatic: 固定不动，如墙和地板。Dynamic: 可以移动，如门。Prefab: 重复使用的物件，每个一个文件。\n物体会被移到同名集合中",
        "為 FBX 匯出對物體分類。\nStatic: 固定不動，如牆和地板。Dynamic: 可以移動，如門。Prefab: 重複使用的物件，每個一個檔案。\n物體會被移到同名集合中",
    ),
    "Apply modifier cho nhân vật mà vẫn giữ shape key.\nChọn các mesh rồi bấm Quét modifier, chọn Giữ hoặc Bỏ cho từng modifier, sau đó bấm Apply.\nArmature chọn Giữ thì không bị apply, để rig vẫn chạy": (
        "Apply modifiers on a character and keep its shape keys.\nSelect the meshes, click Scan Modifiers, choose Keep or Drop for each modifier, then click Apply.\nAn Armature set to Keep is not applied, so the rig still works",
        "シェイプキーを残したまま、キャラクターのモディファイアーを適用します。\nメッシュを選んで「モディファイアーをスキャン」を押し、それぞれ「残す」か「外す」を選んで適用します。\n「残す」にしたアーマチュアは適用されず、リグはそのまま動きます",
        "셰이프 키를 유지한 채 캐릭터의 모디파이어를 적용합니다.\n메시를 선택하고 '모디파이어 스캔'을 누른 뒤, 각각 유지 또는 제거를 고르고 적용을 누르세요.\n유지로 둔 아마튜어는 적용되지 않으므로 리그가 계속 작동합니다",
        "为角色应用修改器，同时保留形态键。\n选择网格后点击“扫描修改器”，为每个修改器选择保留或去除，然后点击应用。\n选择保留的骨架修改器不会被应用，因此绑定仍可使用",
        "為角色套用修改器，同時保留形態鍵。\n選擇網格後點擊「掃描修改器」，為每個修改器選擇保留或去除，然後點擊套用。\n選擇保留的骨架修改器不會被套用，因此綁定仍可使用",
    ),
    "Chọn thư mục rồi xuất FBX cho Unity.\nTích Là nhân vật: một file gồm rig, mesh và animation.\nKhông tích: xuất theo Static / Dynamic / Prefab đã phân loại": (
        "Choose a folder and export FBX files for Unity.\nWith Is Character on: one file with the rig, meshes and animation.\nWith it off: export the sorted Static / Dynamic / Prefab objects",
        "フォルダーを選んでUnity用のFBXを書き出します。\n「キャラクター」オン: リグ、メッシュ、アニメーションを1ファイルに出力。\nオフ: 分類したStatic / Dynamic / Prefabごとに出力",
        "폴더를 고르고 Unity용 FBX를 내보냅니다.\n'캐릭터' 켜짐: 리그, 메시, 애니메이션을 한 파일로 내보냅니다.\n꺼짐: 분류한 Static / Dynamic / Prefab별로 내보냅니다",
        "选择文件夹并为 Unity 导出 FBX。\n勾选“是角色”: 导出一个包含骨架、网格和动画的文件。\n不勾选: 按 Static / Dynamic / Prefab 分类导出",
        "選擇資料夾並為 Unity 匯出 FBX。\n勾選「是角色」: 匯出一個包含骨架、網格和動畫的檔案。\n不勾選: 按 Static / Dynamic / Prefab 分類匯出",
    ),
    "không tìm thấy channel Ucupaint '{}'": (
        "Ucupaint channel '{}' not found",
        "Ucupaintチャンネル '{}' が見つかりません",
        "Ucupaint 채널 '{}'을(를) 찾을 수 없음",
        "找不到 Ucupaint 通道 '{}'",
        "找不到 Ucupaint 通道 '{}'",
    ),
    "channel Ucupaint '{}' chưa bake": (
        "Ucupaint channel '{}' is not baked",
        "Ucupaintチャンネル '{}' がベイクされていません",
        "Ucupaint 채널 '{}'이(가) 베이크되지 않음",
        "Ucupaint 通道 '{}' 尚未烘焙",
        "Ucupaint 通道 '{}' 尚未烘焙",
    ),
    "không đọc được bake target của '{}'": (
        "cannot read the bake target of '{}'",
        "'{}' のベイクターゲットを読み取れません",
        "'{}'의 베이크 대상을 읽을 수 없음",
        "无法读取 '{}' 的烘焙目标",
        "無法讀取 '{}' 的烘焙目標",
    ),
    "'{}' nối từ node '{}' (không hỗ trợ)": (
        "'{}' comes from node '{}' (not supported)",
        "'{}' はノード '{}' に接続されています (非対応)",
        "'{}'이(가) 노드 '{}'에 연결됨 (지원 안 함)",
        "'{}' 连接自节点 '{}' (不支持)",
        "'{}' 連接自節點 '{}' (不支援)",
    ),
    "Mapping {} nối node": (
        "Mapping {} is linked to a node",
        "Mapping {} にノードが接続されています",
        "Mapping {}에 노드가 연결됨",
        "Mapping {} 已连接节点",
        "Mapping {} 已連接節點",
    ),
    "không dùng node": (
        "does not use nodes",
        "ノードを使用していません",
        "노드를 사용하지 않음",
        "未使用节点",
        "未使用節點",
    ),
    "không có Material Output": (
        "no Material Output",
        "マテリアル出力がありません",
        "머티리얼 출력이 없음",
        "没有材质输出节点",
        "沒有材質輸出節點",
    ),
    "Surface không nối từ Principled BSDF": (
        "Surface is not linked to a Principled BSDF",
        "SurfaceがプリンシプルBSDFに接続されていません",
        "Surface가 프린시플드 BSDF에 연결되지 않음",
        "Surface 未连接原理化 BSDF",
        "Surface 未連接原理化 BSDF",
    ),
    "Base Color không phải ảnh": (
        "Base Color is not an image",
        "Base Colorが画像ではありません",
        "Base Color가 이미지가 아님",
        "Base Color 不是图像",
        "Base Color 不是影像",
    ),
    "Combine Materials": (
        "Combine Materials",
        "マテリアルを結合",
        "머티리얼 합치기",
        "合并材质",
        "合併材質",
    ),
    "Gộp material Image/Ucupaint baked -> Principled -> Output của object đang chọn thành atlas Power of 2": (
        "Combine the image / baked Ucupaint -> Principled -> Output materials of the selected objects into a power of 2 atlas",
        "選択オブジェクトの、画像/ベイク済みUcupaint -> Principled -> Output のマテリアルを2の累乗サイズのアトラスにまとめます",
        "선택한 오브젝트의 이미지/베이크된 Ucupaint -> Principled -> Output 머티리얼을 2의 거듭제곱 크기 아틀라스로 합칩니다",
        "将所选物体的图像/已烘焙 Ucupaint -> Principled -> Output 材质合并为 2 的幂尺寸的图集",
        "將所選物體的影像/已烘焙 Ucupaint -> Principled -> Output 材質合併為 2 的冪尺寸的圖集",
    ),
    "Chưa chọn object mesh nào": (
        "No mesh object is selected",
        "メッシュオブジェクトが選択されていません",
        "선택된 메시 오브젝트가 없습니다",
        "未选择任何网格物体",
        "未選擇任何網格物體",
    ),
    "Không có material hợp lệ (Image/Ucupaint baked -> Principled -> Output)": (
        "No valid material (image / baked Ucupaint -> Principled -> Output)",
        "有効なマテリアルがありません (画像/ベイク済みUcupaint -> Principled -> Output)",
        "유효한 머티리얼이 없습니다 (이미지/베이크된 Ucupaint -> Principled -> Output)",
        "没有有效材质 (图像/已烘焙 Ucupaint -> Principled -> Output)",
        "沒有有效材質 (影像/已烘焙 Ucupaint -> Principled -> Output)",
    ),
    "Mọi material hợp lệ đều có texture lặp, không có gì để gộp (xem danh sách trên panel)": (
        "Every valid material has a tiling texture, so there is nothing to combine (see the list in the panel)",
        "有効なマテリアルはすべて繰り返しテクスチャのため、結合するものがありません (パネルの一覧を参照)",
        "유효한 머티리얼이 모두 반복 텍스처라 합칠 것이 없습니다 (패널의 목록 참고)",
        "所有有效材质都带重复纹理，没有可合并的内容 (见面板列表)",
        "所有有效材質都帶重複紋理，沒有可合併的內容 (見面板列表)",
    ),
    "Chưa nhập tên file atlas": (
        "Enter an atlas file name",
        "アトラスのファイル名を入力してください",
        "아틀라스 파일 이름을 입력하세요",
        "请输入图集文件名",
        "請輸入圖集檔名",
    ),
    "Thư mục lưu atlas không tồn tại: {}": (
        "The atlas folder does not exist: {}",
        "アトラスの保存フォルダーがありません: {}",
        "아틀라스 저장 폴더가 없습니다: {}",
        "图集保存文件夹不存在: {}",
        "圖集儲存資料夾不存在: {}",
    ),
    "{}: không có UV map, bỏ qua object": (
        "{}: no UV map, object skipped",
        "{}: UVマップがないためスキップしました",
        "{}: UV 맵이 없어 건너뜀",
        "{}: 没有 UV 贴图，已跳过",
        "{}: 沒有 UV 貼圖，已跳過",
    ),
    "ảnh Base Color không có dữ liệu (mất file?)": (
        "the Base Color image has no data (missing file?)",
        "Base Colorの画像にデータがありません (ファイル紛失?)",
        "Base Color 이미지에 데이터가 없음 (파일 누락?)",
        "Base Color 图像没有数据 (文件丢失?)",
        "Base Color 影像沒有資料 (檔案丟失?)",
    ),
    "Không có material hợp lệ để gộp ({} material có texture lặp)": (
        "No valid material to combine ({} have tiling textures)",
        "結合できるマテリアルがありません ({}個は繰り返しテクスチャ)",
        "합칠 수 있는 머티리얼이 없습니다 ({}개는 반복 텍스처)",
        "没有可合并的有效材质 ({} 个带重复纹理)",
        "沒有可合併的有效材質 ({} 個帶重複紋理)",
    ),
    "Không xếp vừa trong atlas {0}x{0}, hãy tăng Max Atlas Size": (
        "Does not fit in a {0}x{0} atlas, raise Max Atlas Size",
        "{0}x{0}のアトラスに収まりません。最大アトラスサイズを上げてください",
        "{0}x{0} 아틀라스에 들어가지 않습니다. 최대 아틀라스 크기를 늘리세요",
        "无法放入 {0}x{0} 图集，请增大最大图集尺寸",
        "無法放入 {0}x{0} 圖集，請增大最大圖集尺寸",
    ),
    "{} UV nằm ngoài 0..1 -> sẽ lấn sang ô khác trong atlas": (
        "{} UVs are outside 0..1 -> they will spill into other atlas tiles",
        "{}個のUVが0..1の外にあり、アトラスの他のタイルにはみ出します",
        "UV {}개가 0..1 밖에 있어 아틀라스의 다른 칸을 침범합니다",
        "{} 个 UV 超出 0..1 -> 会侵入图集的其他区块",
        "{} 個 UV 超出 0..1 -> 會侵入圖集的其他區塊",
    ),
    "[GE Material Combiner] Bỏ qua:": (
        "[GE Material Combiner] Skipped:",
        "[GE Material Combiner] スキップ:",
        "[GE Material Combiner] 건너뜀:",
        "[GE Material Combiner] 已跳过:",
        "[GE Material Combiner] 已跳過:",
    ),
    "[GE Material Combiner] Texture lặp, không gộp:": (
        "[GE Material Combiner] Tiling texture, not combined:",
        "[GE Material Combiner] 繰り返しテクスチャ、結合なし:",
        "[GE Material Combiner] 반복 텍스처, 합치지 않음:",
        "[GE Material Combiner] 重复纹理，未合并:",
        "[GE Material Combiner] 重複紋理，未合併:",
    ),
    "[GE Material Combiner] Cảnh báo:": (
        "[GE Material Combiner] Warning:",
        "[GE Material Combiner] 警告:",
        "[GE Material Combiner] 경고:",
        "[GE Material Combiner] 警告:",
        "[GE Material Combiner] 警告:",
    ),
    "Gộp {} material -> {}.png ({}x{})": (
        "Combined {} materials -> {}.png ({}x{})",
        "{}個のマテリアルを結合 -> {}.png ({}x{})",
        "머티리얼 {}개를 합침 -> {}.png ({}x{})",
        "已合并 {} 个材质 -> {}.png ({}x{})",
        "已合併 {} 個材質 -> {}.png ({}x{})",
    ),
    " | Atlas có alpha: {} ô trong suốt": (
        " | Atlas has alpha: {} transparent tiles",
        " | アルファあり: 透明タイル{}個",
        " | 알파 있음: 투명 칸 {}개",
        " | 图集含 Alpha: {} 个透明区块",
        " | 圖集含 Alpha: {} 個透明區塊",
    ),
    " | Không gộp {} material texture lặp": (
        " | {} tiling materials not combined",
        " | 繰り返しテクスチャ{}個は結合なし",
        " | 반복 텍스처 {}개는 합치지 않음",
        " | {} 个重复纹理材质未合并",
        " | {} 個重複紋理材質未合併",
    ),
    " | Bỏ qua {} material": (
        " | {} materials skipped",
        " | {}個のマテリアルをスキップ",
        " | 머티리얼 {}개 건너뜀",
        " | 跳过 {} 个材质",
        " | 跳過 {} 個材質",
    ),
    " | {} cảnh báo (xem System Console)": (
        " | {} warnings (see the System Console)",
        " | 警告{}件 (システムコンソールを参照)",
        " | 경고 {}개 (시스템 콘솔 참고)",
        " | {} 条警告 (见系统控制台)",
        " | {} 個警告 (見系統控制台)",
    ),
    "Detect All": (
        "Detect All",
        "すべて検出",
        "모두 찾기",
        "检测全部",
        "檢測全部",
    ),
    "Quét toàn bộ scene, chọn mọi mesh đang hiện có UV và có ít nhất 1 material hợp lệ (Image/Ucupaint baked -> Principled -> Output)": (
        "Scan the whole scene and select every visible mesh with UVs and at least one valid material (image / baked Ucupaint -> Principled -> Output)",
        "シーン全体を調べ、UVと有効なマテリアル (画像/ベイク済みUcupaint -> Principled -> Output) を持つ表示中のメッシュをすべて選択します",
        "씬 전체를 검사해 UV와 유효한 머티리얼(이미지/베이크된 Ucupaint -> Principled -> Output)이 있는 보이는 메시를 모두 선택합니다",
        "扫描整个场景，选择所有可见、有 UV 且至少有一个有效材质的网格 (图像/已烘焙 Ucupaint -> Principled -> Output)",
        "掃描整個場景，選擇所有可見、有 UV 且至少有一個有效材質的網格 (影像/已烘焙 Ucupaint -> Principled -> Output)",
    ),
    "Không tìm thấy object nào có material hợp lệ": (
        "No object with a valid material was found",
        "有効なマテリアルを持つオブジェクトが見つかりません",
        "유효한 머티리얼이 있는 오브젝트를 찾지 못했습니다",
        "未找到带有效材质的物体",
        "未找到帶有效材質的物體",
    ),
    "Đã chọn {} object có material hợp lệ | {} material texture lặp sẽ không gộp": (
        "Selected {} objects with valid materials | {} tiling materials will not be combined",
        "有効なマテリアルのオブジェクトを{}個選択 | 繰り返しテクスチャ{}個は結合されません",
        "유효한 머티리얼이 있는 오브젝트 {}개 선택 | 반복 텍스처 {}개는 합치지 않습니다",
        "已选择 {} 个带有效材质的物体 | {} 个重复纹理材质不会合并",
        "已選擇 {} 個帶有效材質的物體 | {} 個重複紋理材質不會合併",
    ),
    "Kiểm tra texture lặp": (
        "Check Tiling Textures",
        "繰り返しテクスチャを確認",
        "반복 텍스처 확인",
        "检查重复纹理",
        "檢查重複紋理",
    ),
    "Tìm material có texture lặp (UV trải qua hơn 1 ô 0..1, hoặc node Mapping khác mặc định) trên các object đang chọn. Combine cũng tự kiểm tra lại": (
        "Find materials with tiling textures (UVs spanning more than one 0..1 tile, or a changed Mapping node) on the selected objects. Combine also checks again",
        "選択オブジェクトから、繰り返しテクスチャのマテリアル (UVが0..1の1タイルを超える、またはMappingノードが初期値でない) を探します。結合時にも自動で確認します",
        "선택한 오브젝트에서 반복 텍스처 머티리얼(UV가 0..1 한 칸을 넘거나 Mapping 노드가 기본값이 아닌 것)을 찾습니다. 합칠 때도 다시 확인합니다",
        "在所选物体上查找带重复纹理的材质 (UV 跨越多个 0..1 区块，或 Mapping 节点不是默认值)。合并时也会重新检查",
        "在所選物體上尋找帶重複紋理的材質 (UV 跨越多個 0..1 區塊，或 Mapping 節點不是預設值)。合併時也會重新檢查",
    ),
    "{} material có texture lặp": (
        "{} materials with tiling textures",
        "繰り返しテクスチャのマテリアル: {}個",
        "반복 텍스처 머티리얼 {}개",
        "{} 个材质带重复纹理",
        "{} 個材質帶重複紋理",
    ),
    "Chọn các object làm material này bị tính là texture lặp": (
        "Select the objects that make this material count as tiling",
        "このマテリアルが繰り返しと判定された原因のオブジェクトを選択します",
        "이 머티리얼이 반복 텍스처로 판정된 원인 오브젝트를 선택합니다",
        "选择导致此材质被判定为重复纹理的物体",
        "選擇導致此材質被判定為重複紋理的物體",
    ),
    "Không chọn được: object đang ẩn hoặc đã xóa/đổi tên": (
        "Cannot select: the objects are hidden, deleted or renamed",
        "選択できません: オブジェクトが非表示、削除済み、または名前が変わっています",
        "선택할 수 없음: 오브젝트가 숨겨졌거나 삭제 또는 이름이 바뀌었습니다",
        "无法选择: 物体已隐藏、删除或重命名",
        "無法選擇: 物體已隱藏、刪除或重新命名",
    ),
    "Đánh dấu / bỏ đánh dấu 2 mặt cho các object đang chọn (dùng cho nút Split Two-Sided)": (
        "Mark / unmark the selected objects as two-sided (used by Split Two-Sided)",
        "選択オブジェクトに両面マークを付ける/外す (「両面を分離」で使用)",
        "선택한 오브젝트에 양면 표시를 하거나 해제합니다 ('양면 분리'에서 사용)",
        "将所选物体标记/取消标记为双面 (用于“拆分双面”按钮)",
        "將所選物體標記/取消標記為雙面 (用於「拆分雙面」按鈕)",
    ),
    "{} {} object": (
        "{}: {} objects",
        "{}: オブジェクト{}個",
        "{}: 오브젝트 {}개",
        "{}: {} 个物体",
        "{}: {} 個物體",
    ),
    "Đánh dấu 2 mặt": (
        "Marked two-sided",
        "両面マーク",
        "양면 표시",
        "已标记双面",
        "已標記雙面",
    ),
    "Bỏ đánh dấu": (
        "Unmarked",
        "マーク解除",
        "표시 해제",
        "已取消标记",
        "已取消標記",
    ),
    "Split Two-Sided": (
        "Split Two-Sided",
        "両面を分離",
        "양면 분리",
        "拆分双面",
        "拆分雙面",
    ),
    "Sau khi Combine: object được đánh dấu 2 mặt sẽ dùng bản '<atlas>_TwoSided' (chung texture với atlas, tắt Backface Culling). Object còn lại dùng atlas 1 mặt": (
        "After combining: objects marked two-sided use '<atlas>_TwoSided' (same textures, Backface Culling off). The others use the one-sided atlas",
        "結合後: 両面マークのオブジェクトは '<atlas>_TwoSided' (テクスチャは共通、裏面非表示オフ) を使います。他は片面のアトラスを使います",
        "합친 후: 양면 표시된 오브젝트는 '<atlas>_TwoSided'(같은 텍스처, 뒷면 제거 꺼짐)를 사용합니다. 나머지는 단면 아틀라스를 사용합니다",
        "合并之后: 标记为双面的物体使用 '<atlas>_TwoSided' (与图集共用纹理，关闭背面剔除)。其余物体使用单面图集",
        "合併之後: 標記為雙面的物體使用 '<atlas>_TwoSided' (與圖集共用紋理，關閉背面剔除)。其餘物體使用單面圖集",
    ),
    "Đã tách sẵn rồi ({} slot), không có gì cần đổi": (
        "Already split ({} slots), nothing to change",
        "すでに分離済みです ({}スロット)。変更はありません",
        "이미 분리되어 있습니다 (슬롯 {}개). 바꿀 것이 없습니다",
        "已经拆分 ({} 个槽)，无需更改",
        "已經拆分 ({} 個槽)，無需更改",
    ),
    "Không có object 2 mặt nào đang dùng material atlas (đã Combine chưa?)": (
        "No two-sided object uses an atlas material (combined yet?)",
        "アトラスマテリアルを使う両面オブジェクトがありません (結合しましたか?)",
        "아틀라스 머티리얼을 쓰는 양면 오브젝트가 없습니다 (합치기를 했나요?)",
        "没有双面物体使用图集材质 (是否已合并?)",
        "沒有雙面物體使用圖集材質 (是否已合併?)",
    ),
    "Đổi {} slot | Material 2 mặt: {}": (
        "Changed {} slots | Two-sided material: {}",
        "{}スロットを変更 | 両面マテリアル: {}",
        "슬롯 {}개 변경 | 양면 머티리얼: {}",
        "已更改 {} 个槽 | 双面材质: {}",
        "已更改 {} 個槽 | 雙面材質: {}",
    ),
    "không": (
        "none",
        "なし",
        "없음",
        "无",
        "無",
    ),
    "Kiểm tra obj thiếu mat": (
        "Check Missing Materials",
        "マテリアルなしを確認",
        "머티리얼 없는 오브젝트 확인",
        "检查缺失材质",
        "檢查缺失材質",
    ),
    "Tìm mesh chưa có material (không có slot hoặc mọi slot đều trống). Đang chọn mesh thì chỉ kiểm tra các mesh đó, không chọn gì thì kiểm tra cả view layer": (
        "Find meshes without a material (no slot, or only empty slots). Checks the selected meshes, or the whole view layer when nothing is selected",
        "マテリアルのないメッシュ (スロットなし、または全スロットが空) を探します。選択中のメッシュだけ、何も選択していなければビューレイヤー全体を調べます",
        "머티리얼이 없는 메시(슬롯이 없거나 모두 빈 것)를 찾습니다. 선택한 메시만 확인하고, 선택이 없으면 뷰 레이어 전체를 확인합니다",
        "查找没有材质的网格 (没有槽或所有槽为空)。有选择时只检查所选网格，未选择时检查整个视图层",
        "尋找沒有材質的網格 (沒有槽或所有槽為空)。有選擇時只檢查所選網格，未選擇時檢查整個視圖層",
    ),
    "{} / {} mesh {} chưa có mat": (
        "{} / {} meshes {} have no material",
        "{} / {} 個のメッシュ ({}) にマテリアルがありません",
        "메시 {} / {}개({})에 머티리얼이 없습니다",
        "{} / {} 个网格{}没有材质",
        "{} / {} 個網格{}沒有材質",
    ),
    "đang chọn": (
        "selected",
        "選択中",
        "선택됨",
        "(所选)",
        "(所選)",
    ),
    "trong view layer": (
        "in the view layer",
        "ビューレイヤー内",
        "뷰 레이어 전체",
        "(视图层中)",
        "(視圖層中)",
    ),
    "Chọn tất cả": (
        "Select All",
        "すべて選択",
        "모두 선택",
        "全部选择",
        "全部選擇",
    ),
    "Chọn object thiếu mat trong viewport (object đang ẩn không chọn được)": (
        "Select the objects without a material in the viewport (hidden objects cannot be selected)",
        "マテリアルのないオブジェクトをビューポートで選択します (非表示のものは選択できません)",
        "머티리얼이 없는 오브젝트를 뷰포트에서 선택합니다 (숨겨진 오브젝트는 선택할 수 없음)",
        "在视图中选择缺少材质的物体 (隐藏的物体无法选择)",
        "在視圖中選擇缺少材質的物體 (隱藏的物體無法選擇)",
    ),
    "Không chọn được: object đang ẩn, đã xóa/đổi tên hoặc đã có mat": (
        "Cannot select: the objects are hidden, deleted, renamed or already have a material",
        "選択できません: 非表示、削除済み、名前変更、またはすでにマテリアルがあります",
        "선택할 수 없음: 숨김, 삭제, 이름 변경 또는 이미 머티리얼이 있습니다",
        "无法选择: 物体已隐藏、删除、重命名或已有材质",
        "無法選擇: 物體已隱藏、刪除、重新命名或已有材質",
    ),
    "Đã chọn {} object ({} đang ẩn)": (
        "Selected {} objects ({} hidden)",
        "{}個のオブジェクトを選択 ({}個は非表示)",
        "오브젝트 {}개 선택 ({}개 숨김)",
        "已选择 {} 个物体 ({} 个隐藏)",
        "已選擇 {} 個物體 ({} 個隱藏)",
    ),
    "Gán mat": (
        "Assign Material",
        "マテリアルを割り当て",
        "머티리얼 지정",
        "指定材质",
        "指定材質",
    ),
    "Gán material đã chọn cho mọi object trong danh sách thiếu mat": (
        "Assign the chosen material to every object in the missing list",
        "選んだマテリアルを、一覧のすべてのオブジェクトに割り当てます",
        "고른 머티리얼을 목록의 모든 오브젝트에 지정합니다",
        "将所选材质指定给缺失列表中的所有物体",
        "將所選材質指定給缺失列表中的所有物體",
    ),
    "Đã gán '{}' cho {} object, còn {} object không sửa được (link từ file khác)": (
        "Assigned '{}' to {} objects, {} could not be changed (linked from another file)",
        "'{}' を{}個に割り当てました。{}個は変更できません (他ファイルからリンク)",
        "'{}'을(를) 오브젝트 {}개에 지정, {}개는 수정할 수 없음 (다른 파일에서 링크됨)",
        "已将 '{}' 指定给 {} 个物体，{} 个无法修改 (链接自其他文件)",
        "已將 '{}' 指定給 {} 個物體，{} 個無法修改 (連結自其他檔案)",
    ),
    "Đã gán '{}' cho {} object": (
        "Assigned '{}' to {} objects",
        "'{}' を{}個のオブジェクトに割り当てました",
        "'{}'을(를) 오브젝트 {}개에 지정했습니다",
        "已将 '{}' 指定给 {} 个物体",
        "已將 '{}' 指定給 {} 個物體",
    ),
    "Chọn thư mục ghi file FBX (mở sẵn tại thư mục đã chọn, hoặc thư mục chứa file .blend)": (
        "Choose the folder for the FBX files (opens at the chosen folder, or next to the .blend file)",
        "FBXの保存フォルダーを選びます (選択済みのフォルダー、または.blendのあるフォルダーで開きます)",
        "FBX 파일을 저장할 폴더를 고릅니다 (선택한 폴더나 .blend가 있는 폴더에서 열림)",
        "选择 FBX 文件的保存文件夹 (默认打开已选文件夹或 .blend 所在文件夹)",
        "選擇 FBX 檔案的儲存資料夾 (預設開啟已選資料夾或 .blend 所在資料夾)",
    ),
    "Đổi thư mục xuất": (
        "Change Export Folder",
        "出力フォルダーを変更",
        "내보내기 폴더 변경",
        "更改导出文件夹",
        "更改匯出資料夾",
    ),
    "Đổi thư mục của mọi Collection Exporter FBX trong file này. Giữ nguyên tên file và các thiết lập khác, không tự xuất": (
        "Change the folder of every FBX collection exporter in this file. File names and other settings stay the same, and nothing is exported",
        "このファイルにあるすべてのFBXコレクションエクスポーターのフォルダーを変更します。ファイル名や他の設定は変わらず、書き出しもしません",
        "이 파일의 모든 FBX 컬렉션 익스포터의 폴더를 바꿉니다. 파일 이름과 다른 설정은 그대로이며 내보내기는 하지 않습니다",
        "更改此文件中所有 FBX 集合导出器的文件夹。文件名和其他设置保持不变，不会自动导出",
        "更改此檔案中所有 FBX 集合匯出器的資料夾。檔名和其他設定保持不變，不會自動匯出",
    ),
    "Chưa chọn thư mục xuất và file này chưa Combine (không có thư mục atlas)": (
        "No export folder is set and this file has not been combined (no atlas folder)",
        "出力フォルダーが未設定で、このファイルはまだ結合していません (アトラスのフォルダーなし)",
        "내보내기 폴더가 없고 이 파일은 아직 합치지 않았습니다 (아틀라스 폴더 없음)",
        "未选择导出文件夹，且此文件尚未合并 (没有图集文件夹)",
        "未選擇匯出資料夾，且此檔案尚未合併 (沒有圖集資料夾)",
    ),
    "Thư mục không tồn tại: {}": (
        "The folder does not exist: {}",
        "フォルダーがありません: {}",
        "폴더가 없습니다: {}",
        "文件夹不存在: {}",
        "資料夾不存在: {}",
    ),
    "File này không có Collection Exporter FBX nào": (
        "This file has no FBX collection exporter",
        "このファイルにFBXコレクションエクスポーターはありません",
        "이 파일에는 FBX 컬렉션 익스포터가 없습니다",
        "此文件没有 FBX 集合导出器",
        "此檔案沒有 FBX 集合匯出器",
    ),
    "Có 2 bộ xuất trùng tên file, hãy đổi tên trước để không ghi đè nhau": (
        "Two exporters share a file name, rename one first so they do not overwrite each other",
        "同じファイル名のエクスポーターが2つあります。上書きを防ぐため先に名前を変えてください",
        "파일 이름이 같은 익스포터가 2개 있습니다. 서로 덮어쓰지 않도록 먼저 이름을 바꾸세요",
        "有两个导出器文件名相同，请先重命名以免互相覆盖",
        "有兩個匯出器檔名相同，請先重新命名以免互相覆蓋",
    ),
    "Đã đổi {} bộ xuất FBX sang {}": (
        "Moved {} FBX exporters to {}",
        "{}個のFBXエクスポーターを {} に変更しました",
        "FBX 익스포터 {}개를 {}(으)로 변경했습니다",
        "已将 {} 个 FBX 导出器改到 {}",
        "已將 {} 個 FBX 匯出器改到 {}",
    ),
    "Đánh dấu các object đang chọn là Static / Dynamic / Prefab và chuyển vào collection cùng tên. Object con chưa có phân loại riêng đi theo cha. Bỏ phân loại = trả về collection cũ": (
        "Sort the selected objects as Static / Dynamic / Prefab and move them to the collection of the same name. Children without their own sorting follow the parent. Clear Sorting puts them back in their old collection",
        "選択オブジェクトをStatic / Dynamic / Prefabに分類し、同名のコレクションに移します。個別の分類がない子は親に従います。「分類を解除」で元のコレクションに戻ります",
        "선택한 오브젝트를 Static / Dynamic / Prefab으로 분류하고 같은 이름의 컬렉션으로 옮깁니다. 따로 분류하지 않은 자식은 부모를 따릅니다. 분류 해제는 원래 컬렉션으로 되돌립니다",
        "将所选物体标记为 Static / Dynamic / Prefab 并移到同名集合。没有单独分类的子物体跟随父级。取消分类会将其放回原集合",
        "將所選物體標記為 Static / Dynamic / Prefab 並移到同名集合。沒有單獨分類的子物體跟隨父級。取消分類會將其放回原集合",
    ),
    "Bỏ phân loại {} object, trả về collection cũ {} object": (
        "Cleared sorting on {} objects, {} moved back to their old collection",
        "{}個の分類を解除し、{}個を元のコレクションに戻しました",
        "오브젝트 {}개의 분류를 해제하고 {}개를 원래 컬렉션으로 되돌렸습니다",
        "已取消 {} 个物体的分类，{} 个已放回原集合",
        "已取消 {} 個物體的分類，{} 個已放回原集合",
    ),
    "Mark {} {} object (+{} object con) -> collection '{}'": (
        "Marked {}: {} objects (+{} children) -> collection '{}'",
        "{} に分類: {}個 (+子{}個) -> コレクション '{}'",
        "{}(으)로 분류: 오브젝트 {}개 (+자식 {}개) -> 컬렉션 '{}'",
        "已标记 {}: {} 个物体 (+{} 个子物体) -> 集合 '{}'",
        "已標記 {}: {} 個物體 (+{} 個子物體) -> 集合 '{}'",
    ),
    "Chọn mọi object thuộc phân loại này (tính cả object con đi theo cha, bỏ qua object đang ẩn)": (
        "Select every object of this kind (including children that follow a parent, skipping hidden objects)",
        "この分類のオブジェクトをすべて選択します (親に従う子を含み、非表示は除く)",
        "이 분류의 오브젝트를 모두 선택합니다 (부모를 따르는 자식 포함, 숨겨진 것은 제외)",
        "选择此分类的所有物体 (包括跟随父级的子物体，跳过隐藏物体)",
        "選擇此分類的所有物體 (包括跟隨父級的子物體，跳過隱藏物體)",
    ),
    "Không có object {} nào đang hiện": (
        "No visible {} object",
        "表示中の {} オブジェクトがありません",
        "보이는 {} 오브젝트가 없습니다",
        "没有可见的 {} 物体",
        "沒有可見的 {} 物體",
    ),
    "Xuất FBX theo phân loại": (
        "Export Sorted FBX",
        "分類ごとにFBX出力",
        "분류별 FBX 내보내기",
        "按分类导出 FBX",
        "按分類匯出 FBX",
    ),
    "Static -> '<tên> Static.fbx', Dynamic -> '<tên> Dynamic.fbx', mỗi Prefab (kèm object con) -> Prefab/<tên món>.fbx với origin ở giữa đáy. Ghi đè file cũ, không sửa object trong scene": (
        "Static -> '<name> Static.fbx', Dynamic -> '<name> Dynamic.fbx', each Prefab (with its children) -> Prefab/<item name>.fbx with its origin at the bottom center. Overwrites old files, does not change the scene",
        "Static -> '<名前> Static.fbx'、Dynamic -> '<名前> Dynamic.fbx'、Prefabは子も含めて1つずつ Prefab/<アイテム名>.fbx (原点は底面中央)。古いファイルは上書きし、シーンは変更しません",
        "Static -> '<이름> Static.fbx', Dynamic -> '<이름> Dynamic.fbx', 각 Prefab(자식 포함) -> Prefab/<아이템 이름>.fbx (원점은 바닥 중앙). 기존 파일을 덮어쓰며 씬의 오브젝트는 바꾸지 않습니다",
        "Static -> '<名称> Static.fbx'，Dynamic -> '<名称> Dynamic.fbx'，每个 Prefab (含子物体) -> Prefab/<物件名>.fbx，原点在底部中心。覆盖旧文件，不修改场景中的物体",
        "Static -> '<名稱> Static.fbx'，Dynamic -> '<名稱> Dynamic.fbx'，每個 Prefab (含子物體) -> Prefab/<物件名>.fbx，原點在底部中心。覆蓋舊檔案，不修改場景中的物體",
    ),
    "Chưa chọn thư mục xuất (và file chưa Combine nên không có thư mục atlas)": (
        "No export folder is set (and no atlas folder, because this file has not been combined)",
        "出力フォルダーが未設定です (未結合のためアトラスのフォルダーもありません)",
        "내보내기 폴더가 없습니다 (합치기 전이라 아틀라스 폴더도 없음)",
        "未选择导出文件夹 (且文件未合并，没有图集文件夹)",
        "未選擇匯出資料夾 (且檔案未合併，沒有圖集資料夾)",
    ),
    "Chưa có object nào được phân loại Static / Dynamic / Prefab": (
        "No object is sorted as Static / Dynamic / Prefab yet",
        "Static / Dynamic / Prefabに分類されたオブジェクトがありません",
        "Static / Dynamic / Prefab으로 분류된 오브젝트가 없습니다",
        "还没有物体被分类为 Static / Dynamic / Prefab",
        "還沒有物體被分類為 Static / Dynamic / Prefab",
    ),
    "Có Prefab trùng tên file, file sau sẽ đè file trước": (
        "Some Prefabs share a file name, later files overwrite earlier ones",
        "ファイル名が同じPrefabがあり、後のファイルが前のものを上書きします",
        "파일 이름이 같은 Prefab이 있어 나중 파일이 앞 파일을 덮어씁니다",
        "有 Prefab 文件名重复，后面的文件会覆盖前面的",
        "有 Prefab 檔名重複，後面的檔案會覆蓋前面的",
    ),
    "Xuất vào {}: Static {} obj, Dynamic {} obj, Prefab {} file": (
        "Exported to {}: Static {} obj, Dynamic {} obj, Prefab {} files",
        "{} に出力: Static {}個、Dynamic {}個、Prefab {}ファイル",
        "{}(으)로 내보냄: Static {}개, Dynamic {}개, Prefab 파일 {}개",
        "已导出到 {}: Static {} 个，Dynamic {} 个，Prefab {} 个文件",
        "已匯出到 {}: Static {} 個，Dynamic {} 個，Prefab {} 個檔案",
    ),
    " | Chưa có material atlas nào (chưa Combine?)": (
        " | No atlas material yet (not combined?)",
        " | アトラスマテリアルがありません (未結合?)",
        " | 아틀라스 머티리얼이 없습니다 (아직 안 합쳤나요?)",
        " | 还没有图集材质 (尚未合并?)",
        " | 還沒有圖集材質 (尚未合併?)",
    ),
    "Nhân vật gốc": (
        "Original Character",
        "元キャラクター",
        "원본 캐릭터",
        "角色原件",
        "角色原件",
    ),
    "Giữ": (
        "Keep",
        "残す",
        "유지",
        "保留",
        "保留",
    ),
    "Apply vào mesh, vẫn còn shape key (riêng Armature được giữ nguyên để rig chạy)": (
        "Apply it to the mesh and keep the shape keys (an Armature stays a modifier so the rig works)",
        "シェイプキーを残したままメッシュに適用します (アーマチュアだけはリグ用にそのまま残します)",
        "셰이프 키를 유지한 채 메시에 적용합니다 (아마튜어는 리그가 작동하도록 그대로 둡니다)",
        "应用到网格并保留形态键 (骨架修改器保持不变，使绑定可用)",
        "套用到網格並保留形態鍵 (骨架修改器保持不變，使綁定可用)",
    ),
    "Bỏ": (
        "Drop",
        "外す",
        "제거",
        "去除",
        "去除",
    ),
    "Xóa modifier, không apply": (
        "Delete the modifier without applying it",
        "適用せずにモディファイアーを削除します",
        "적용하지 않고 모디파이어를 삭제합니다",
        "删除修改器，不应用",
        "刪除修改器，不套用",
    ),
    "Quét modifier": (
        "Scan Modifiers",
        "モディファイアーをスキャン",
        "모디파이어 스캔",
        "扫描修改器",
        "掃描修改器",
    ),
    "Liệt kê modifier đang bật (viewport hoặc render) trên các object đang chọn, modifier của body đứng trước": (
        "List the enabled modifiers (viewport or render) of the selected objects, the body's first",
        "選択オブジェクトの有効なモディファイアー (ビューポートまたはレンダー) を、ボディのものから順に一覧にします",
        "선택한 오브젝트에서 켜져 있는 모디파이어(뷰포트 또는 렌더)를 바디의 것부터 나열합니다",
        "列出所选物体上启用的修改器 (视图或渲染)，身体的修改器排在最前",
        "列出所選物體上啟用的修改器 (視圖或渲染)，身體的修改器排在最前",
    ),
    "Các object đang chọn không có modifier nào đang bật": (
        "The selected objects have no enabled modifier",
        "選択オブジェクトに有効なモディファイアーがありません",
        "선택한 오브젝트에 켜져 있는 모디파이어가 없습니다",
        "所选物体没有启用的修改器",
        "所選物體沒有啟用的修改器",
    ),
    "Chuẩn: {}. {} modifier trên {} object": (
        "Reference: {}. {} modifiers on {} objects",
        "基準: {}。モディファイアー{}個、オブジェクト{}個",
        "기준: {}. 모디파이어 {}개, 오브젝트 {}개",
        "基准: {}。{} 个修改器，{} 个物体",
        "基準: {}。{} 個修改器，{} 個物體",
    ),
    "{}: shape key '{}' làm số đỉnh thay đổi sau modifier (thường do Mirror Merge, Weld hoặc Decimate)": (
        "{}: shape key '{}' changes the vertex count after the modifiers (usually Mirror Merge, Weld or Decimate)",
        "{}: シェイプキー '{}' でモディファイアー後の頂点数が変わります (多くはMirrorのマージ、Weld、Decimateが原因)",
        "{}: 셰이프 키 '{}' 때문에 모디파이어 이후 버텍스 수가 달라집니다 (보통 Mirror 병합, Weld, Decimate 때문)",
        "{}: 形态键 '{}' 使修改器之后的顶点数改变 (通常由 Mirror 合并、Weld 或 Decimate 引起)",
        "{}: 形態鍵 '{}' 使修改器之後的頂點數改變 (通常由 Mirror 合併、Weld 或 Decimate 引起)",
    ),
    "Apply, giữ shape key": (
        "Apply, Keep Shape Keys",
        "適用 (シェイプキーを維持)",
        "적용 (셰이프 키 유지)",
        "应用并保留形态键",
        "套用並保留形態鍵",
    ),
    "Trên các object đang chọn: apply modifier chọn Giữ (vẫn còn shape key), xóa modifier chọn Bỏ. Armature chọn Giữ vẫn là modifier để rig chạy": (
        "On the selected objects: apply the modifiers set to Keep (shape keys stay) and delete those set to Drop. An Armature set to Keep stays a modifier so the rig works",
        "選択オブジェクトに対して、「残す」のモディファイアーを適用 (シェイプキーは維持) し、「外す」のものを削除します。「残す」のアーマチュアはリグ用にモディファイアーのまま残ります",
        "선택한 오브젝트에서 유지로 둔 모디파이어를 적용하고(셰이프 키 유지), 제거로 둔 것은 삭제합니다. 유지로 둔 아마튜어는 리그가 작동하도록 모디파이어로 남습니다",
        "对所选物体: 应用选择保留的修改器 (形态键不丢失)，删除选择去除的修改器。选择保留的骨架修改器仍为修改器，使绑定可用",
        "對所選物體: 套用選擇保留的修改器 (形態鍵不丟失)，刪除選擇去除的修改器。選擇保留的骨架修改器仍為修改器，使綁定可用",
    ),
    "{}: modifier '{}' chưa có trong danh sách, hãy Quét lại": (
        "{}: modifier '{}' is not in the list, scan again",
        "{}: モディファイアー '{}' が一覧にありません。もう一度スキャンしてください",
        "{}: 모디파이어 '{}'이(가) 목록에 없습니다. 다시 스캔하세요",
        "{}: 修改器 '{}' 不在列表中，请重新扫描",
        "{}: 修改器 '{}' 不在列表中，請重新掃描",
    ),
    "Đã apply {} object, giữ {} shape key": (
        "Applied {} objects, kept {} shape keys",
        "{}個のオブジェクトに適用、シェイプキー{}個を維持",
        "오브젝트 {}개에 적용, 셰이프 키 {}개 유지",
        "已应用 {} 个物体，保留 {} 个形态键",
        "已套用 {} 個物體，保留 {} 個形態鍵",
    ),
    "Xuất FBX nhân vật": (
        "Export Character FBX",
        "キャラクターFBXを出力",
        "캐릭터 FBX 내보내기",
        "导出角色 FBX",
        "匯出角色 FBX",
    ),
    "Xuất rig, các mesh đang hiện của rig và mọi action ra '<tên>.fbx' (không có đuôi). Ghi đè file cũ, không sửa object trong scene": (
        "Export the rig, its visible meshes and every action to '<name>.fbx' (no suffix). Overwrites the old file, does not change the scene",
        "リグ、表示中のメッシュ、すべてのアクションを '<名前>.fbx' (接尾辞なし) に出力します。古いファイルは上書きし、シーンは変更しません",
        "리그, 보이는 메시, 모든 액션을 '<이름>.fbx'(접미사 없음)로 내보냅니다. 기존 파일을 덮어쓰며 씬의 오브젝트는 바꾸지 않습니다",
        "将骨架、其可见网格和所有动作导出为 '<名称>.fbx' (无后缀)。覆盖旧文件，不修改场景中的物体",
        "將骨架、其可見網格和所有動作匯出為 '<名稱>.fbx' (無後綴)。覆蓋舊檔案，不修改場景中的物體",
    ),
    "Chưa chọn thư mục xuất, hoặc thư mục không tồn tại: {}": (
        "No export folder is set, or it does not exist: {}",
        "出力フォルダーが未設定か、存在しません: {}",
        "내보내기 폴더가 없거나 존재하지 않습니다: {}",
        "未选择导出文件夹，或文件夹不存在: {}",
        "未選擇匯出資料夾，或資料夾不存在: {}",
    ),
    "Chưa thấy nhân vật: hãy chọn rig hoặc 1 mesh của nhân vật": (
        "No character found: select the rig or one character mesh",
        "キャラクターが見つかりません: リグかキャラのメッシュを1つ選択してください",
        "캐릭터를 찾지 못했습니다: 리그나 캐릭터 메시 하나를 선택하세요",
        "未找到角色: 请选择骨架或角色的一个网格",
        "未找到角色: 請選擇骨架或角色的一個網格",
    ),
    "Còn modifier chưa apply ở panel Nhân vật: {}": (
        "Modifiers not applied yet in the Character panel: {}",
        "キャラクターパネルで未適用のモディファイアーがあります: {}",
        "캐릭터 패널에서 아직 적용하지 않은 모디파이어가 있습니다: {}",
        "角色面板中还有未应用的修改器: {}",
        "角色面板中還有未套用的修改器: {}",
    ),
    "Đã xuất {}: {} + {} mesh": (
        "Exported {}: {} + {} meshes",
        "{} を出力: {} + メッシュ{}個",
        "{} 내보냄: {} + 메시 {}개",
        "已导出 {}: {} + {} 个网格",
        "已匯出 {}: {} + {} 個網格",
    ),
    "Padding (px)": (
        "Padding (px)",
        "余白 (px)",
        "여백 (px)",
        "边距 (px)",
        "邊距 (px)",
    ),
    "Viền đệm quanh mỗi ảnh trong atlas, chống lem màu khi game engine tạo mipmap. Ảnh được thu nhỏ một chút để chừa viền, 0 = giữ nguyên pixel": (
        "Border around each image in the atlas, so colors do not bleed when the game engine builds mipmaps. Images shrink slightly to make room, 0 = keep the pixels as they are",
        "アトラス内の各画像のまわりの余白です。ゲームエンジンがミップマップを作るときの色にじみを防ぎます。余白の分だけ画像が少し縮みます。0 = ピクセルをそのまま維持",
        "아틀라스 안 각 이미지 둘레의 여백으로, 게임 엔진이 밉맵을 만들 때 색이 번지는 것을 막습니다. 여백만큼 이미지가 조금 줄어들며 0 = 픽셀 그대로 유지",
        "图集中每张图像周围的边距，防止游戏引擎生成 mipmap 时串色。图像会略微缩小以留出边距，0 = 保持原像素",
        "圖集中每張影像周圍的邊距，防止遊戲引擎生成 mipmap 時串色。影像會略微縮小以留出邊距，0 = 保持原像素",
    ),
    "Max Atlas Size": (
        "Max Atlas Size",
        "最大アトラスサイズ",
        "최대 아틀라스 크기",
        "最大图集尺寸",
        "最大圖集尺寸",
    ),
    "Kích thước atlas tối đa (atlas thực tế là Power of 2 nhỏ nhất vừa đủ)": (
        "Largest atlas size allowed (the actual atlas is the smallest power of 2 that fits)",
        "アトラスの最大サイズ (実際には収まる最小の2の累乗になります)",
        "아틀라스의 최대 크기 (실제 아틀라스는 들어맞는 가장 작은 2의 거듭제곱)",
        "图集的最大尺寸 (实际图集为刚好容纳的最小 2 的幂)",
        "圖集的最大尺寸 (實際圖集為剛好容納的最小 2 的冪)",
    ),
    "Ẩn/hiện danh sách": (
        "Show/Hide List",
        "一覧の表示/非表示",
        "목록 표시/숨기기",
        "显示/隐藏列表",
        "顯示/隱藏列表",
    ),
    "Ẩn/hiện danh sách material của các object đang chọn": (
        "Show or hide the materials of the selected objects",
        "選択オブジェクトのマテリアル一覧を表示/非表示にします",
        "선택한 오브젝트의 머티리얼 목록을 표시하거나 숨깁니다",
        "显示或隐藏所选物体的材质列表",
        "顯示或隱藏所選物體的材質列表",
    ),
    "Ẩn/hiện danh sách object thiếu mat": (
        "Show or hide the objects without a material",
        "マテリアルのないオブジェクトの一覧を表示/非表示にします",
        "머티리얼이 없는 오브젝트 목록을 표시하거나 숨깁니다",
        "显示或隐藏缺少材质的物体列表",
        "顯示或隱藏缺少材質的物體列表",
    ),
    "Ẩn/hiện danh sách material có texture lặp": (
        "Show or hide the materials with tiling textures",
        "繰り返しテクスチャのマテリアル一覧を表示/非表示にします",
        "반복 텍스처 머티리얼 목록을 표시하거나 숨깁니다",
        "显示或隐藏带重复纹理的材质列表",
        "顯示或隱藏帶重複紋理的材質列表",
    ),
    "Ép gộp": (
        "Force Combine",
        "強制結合",
        "강제 합치기",
        "强制合并",
        "強制合併",
    ),
    "Vẫn gộp material này vào atlas dù texture lặp (phần UV ngoài 0..1 sẽ lấn sang ô khác)": (
        "Put this material in the atlas even though its texture tiles (UVs outside 0..1 spill into other tiles)",
        "繰り返しテクスチャでもアトラスに入れます (0..1の外のUVは他のタイルにはみ出します)",
        "반복 텍스처라도 아틀라스에 넣습니다 (0..1 밖의 UV는 다른 칸을 침범함)",
        "即使纹理重复，仍将此材质合并到图集 (0..1 之外的 UV 会侵入其他区块)",
        "即使紋理重複，仍將此材質合併到圖集 (0..1 之外的 UV 會侵入其他區塊)",
    ),
    "Thư mục xuất": (
        "Export Folder",
        "出力フォルダー",
        "내보내기 폴더",
        "导出文件夹",
        "匯出資料夾",
    ),
    "Thư mục ghi file FBX. Để trống = dùng chung thư mục với atlas": (
        "Folder for the FBX files. Empty = use the atlas folder",
        "FBXの保存フォルダー。空欄 = アトラスと同じフォルダー",
        "FBX 파일을 저장할 폴더. 비워 두면 아틀라스 폴더를 함께 사용",
        "FBX 文件的保存文件夹。留空 = 与图集使用同一文件夹",
        "FBX 檔案的儲存資料夾。留空 = 與圖集使用同一資料夾",
    ),
    "Material sẽ gán cho các object chưa có mat": (
        "Material to give to the objects without one",
        "マテリアルのないオブジェクトに割り当てるマテリアル",
        "머티리얼이 없는 오브젝트에 지정할 머티리얼",
        "将指定给缺少材质物体的材质",
        "將指定給缺少材質物體的材質",
    ),
    "Collection chứa object {} (chưa có thì tự tạo khi mark)": (
        "Collection for {} objects (created when you mark objects if it does not exist)",
        "{} オブジェクトを入れるコレクション (なければ分類時に自動で作成)",
        "{} 오브젝트를 담는 컬렉션 (없으면 분류할 때 자동 생성)",
        "存放 {} 物体的集合 (不存在时会在标记时自动创建)",
        "存放 {} 物體的集合 (不存在時會在標記時自動建立)",
    ),
    "Tên file": (
        "File Name",
        "ファイル名",
        "파일 이름",
        "文件名",
        "檔名",
    ),
    "Tên gốc của FBX: '<tên> Static.fbx', '<tên> Dynamic.fbx'. Để trống = tên file .blend": (
        "Base name of the FBX: '<name> Static.fbx', '<name> Dynamic.fbx'. Empty = the .blend file name",
        "FBXの基本名: '<名前> Static.fbx'、'<名前> Dynamic.fbx'。空欄 = .blendのファイル名",
        "FBX의 기본 이름: '<이름> Static.fbx', '<이름> Dynamic.fbx'. 비워 두면 .blend 파일 이름",
        "FBX 的基础名称: '<名称> Static.fbx'、'<名称> Dynamic.fbx'。留空 = .blend 文件名",
        "FBX 的基礎名稱: '<名稱> Static.fbx'、'<名稱> Dynamic.fbx'。留空 = .blend 檔名",
    ),
    "Là nhân vật": (
        "Is Character",
        "キャラクター",
        "캐릭터",
        "是角色",
        "是角色",
    ),
    "Xuất '<tên>.fbx' gồm rig, mesh và animation, không thêm đuôi Static / Dynamic": (
        "Export '<name>.fbx' with the rig, meshes and animation, without a Static / Dynamic suffix",
        "リグ、メッシュ、アニメーションを '<名前>.fbx' に出力し、Static / Dynamicは付けません",
        "리그, 메시, 애니메이션을 '<이름>.fbx'로 내보내며 Static / Dynamic 접미사를 붙이지 않습니다",
        "导出 '<名称>.fbx'，包含骨架、网格和动画，不加 Static / Dynamic 后缀",
        "匯出 '<名稱>.fbx'，包含骨架、網格和動畫，不加 Static / Dynamic 後綴",
    ),
    "Object lấy làm chuẩn khi quét modifier. Để trống = tự tìm trong các object đang chọn (tên có 'body', nhiều modifier nhất)": (
        "Reference object when scanning modifiers. Empty = found among the selected objects (name contains 'body', most modifiers)",
        "モディファイアーをスキャンするときの基準オブジェクト。空欄 = 選択中から自動検出 (名前に 'body' を含み、モディファイアーが最多)",
        "모디파이어를 스캔할 때 기준이 되는 오브젝트. 비워 두면 선택한 오브젝트에서 자동으로 찾음 (이름에 'body' 포함, 모디파이어가 가장 많은 것)",
        "扫描修改器时作为基准的物体。留空 = 在所选物体中自动查找 (名称含 'body'，修改器最多)",
        "掃描修改器時作為基準的物體。留空 = 在所選物體中自動尋找 (名稱含 'body'，修改器最多)",
    ),
    "Cất bản gốc": (
        "Store Original",
        "元を保管",
        "원본 보관",
        "保存原件",
        "保留原件",
    ),
    "Cất bản sao còn đủ modifier vào collection ẩn '{}'": (
        "Store a copy with all its modifiers in the hidden collection '{}'",
        "すべてのモディファイアーを残したコピーを、非表示コレクション '{}' に保管します",
        "모든 모디파이어가 남아 있는 사본을 숨겨진 컬렉션 '{}'에 보관합니다",
        "将保留全部修改器的副本存入隐藏集合 '{}'",
        "將保留全部修改器的副本存入隱藏集合 '{}'",
    ),
}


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
    GEMC_OT_help,
    GEMC_PT_language,
    GEMC_PT_panel,
    GEMC_PT_character,
    GEMC_PT_export,
)


def register_props():
    # Tên và chú thích dùng T() nên phải đăng ký lại khi đổi ngôn ngữ (xem relocalize).
    bpy.types.Scene.gemc_padding = IntProperty(
        name=T("Padding (px)"),
        description=(
            T("Viền đệm quanh mỗi ảnh trong atlas, chống lem màu khi game engine tạo mipmap. "
            "Ảnh được thu nhỏ một chút để chừa viền, 0 = giữ nguyên pixel")
        ),
        default=4,
        min=0,
        max=64,
    )
    bpy.types.Scene.gemc_max_size = EnumProperty(
        name=T("Max Atlas Size"),
        description=T("Kích thước atlas tối đa (atlas thực tế là Power of 2 nhỏ nhất vừa đủ)"),
        items=[(str(s), str(s), "") for s in (1024, 2048, 4096, 8192, 16384)],
        default="8192",
    )
    bpy.types.Scene.gemc_show_selected = BoolProperty(
        name=T("Ẩn/hiện danh sách"),
        description=T("Ẩn/hiện danh sách material của các object đang chọn"),
        default=True,
    )
    bpy.types.Scene.gemc_show_missing = BoolProperty(
        name=T("Ẩn/hiện danh sách"),
        description=T("Ẩn/hiện danh sách object thiếu mat"),
        default=True,
    )
    # Danh sách material có texture lặp (kết quả lần kiểm tra gần nhất).
    bpy.types.Scene.gemc_tiled = CollectionProperty(type=GEMC_TiledItem)
    bpy.types.Scene.gemc_tiled_checked = BoolProperty()
    bpy.types.Scene.gemc_show_tiled = BoolProperty(
        name=T("Ẩn/hiện danh sách"),
        description=T("Ẩn/hiện danh sách material có texture lặp"),
        default=False,
    )
    # Lưu trên chính material nên kiểm tra lại không mất lựa chọn.
    bpy.types.Material.gemc_force_atlas = BoolProperty(
        name=T("Ép gộp"),
        description=T("Vẫn gộp material này vào atlas dù texture lặp (phần UV ngoài 0..1 sẽ lấn sang ô khác)"),
    )
    bpy.types.Scene.gemc_export_dir = StringProperty(
        name=T("Thư mục xuất"),
        description=T("Thư mục ghi file FBX. Để trống = dùng chung thư mục với atlas"),
    )
    bpy.types.Scene.gemc_atlas_dir = StringProperty()  # Combine tự ghi, không hiện trên panel
    # Danh sách object thiếu mat + material dùng để gán.
    bpy.types.Scene.gemc_missing = CollectionProperty(type=GEMC_MissingItem)
    bpy.types.Scene.gemc_missing_index = IntProperty()
    bpy.types.Scene.gemc_missing_checked = BoolProperty()  # đã bấm kiểm tra lần nào chưa
    bpy.types.Scene.gemc_fill_material = PointerProperty(
        name="Mat",
        description=T("Material sẽ gán cho các object chưa có mat"),
        type=bpy.types.Material,
    )
    # Tên collection của từng phân loại + tên gốc của file FBX khi xuất theo phân loại.
    for role, label, _, prop, default in ROLES:
        setattr(bpy.types.Scene, prop, StringProperty(
            name=label,
            description=T("Collection chứa object {} (chưa có thì tự tạo khi mark)", label),
            default=default,
        ))
    bpy.types.Scene.geh_export_name = StringProperty(
        name=T("Tên file"),
        description=T("Tên gốc của FBX: '<tên> Static.fbx', '<tên> Dynamic.fbx'. Để trống = tên file .blend"),
    )
    bpy.types.Scene.geh_export_character = BoolProperty(
        name=T("Là nhân vật"),
        description=T("Xuất '<tên>.fbx' gồm rig, mesh và animation, không thêm đuôi Static / Dynamic"),
    )
    # Nhân vật: danh sách modifier của lần quét gần nhất + lựa chọn Giữ / Bỏ.
    bpy.types.Scene.geh_char_body = PointerProperty(
        name="Body",
        description=(
            T("Object lấy làm chuẩn khi quét modifier. Để trống = tự tìm trong các object đang chọn "
            "(tên có 'body', nhiều modifier nhất)")
        ),
        type=bpy.types.Object,
        poll=lambda self, obj: obj.type == 'MESH',
    )
    bpy.types.Scene.geh_char_body_auto = StringProperty()  # tên body do addon tự nhận, không hiện trên panel
    bpy.types.Scene.geh_char_modifiers = CollectionProperty(type=GEMC_CharModifier)
    bpy.types.Scene.geh_char_backup = BoolProperty(
        name=T("Cất bản gốc"),
        description=T("Cất bản sao còn đủ modifier vào collection ẩn '{}'", T(CHAR_BACKUP_COLLECTION)),
        default=True,
    )


def register():
    bpy.utils.register_class(GEMC_AP_preferences)  # giữ ngôn ngữ đang chọn, cần có trước
    for c in _classes:
        bpy.utils.register_class(c)
    register_props()


def unregister_props():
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


def unregister():
    if bpy.app.timers.is_registered(relocalize):
        bpy.app.timers.unregister(relocalize)
    unregister_props()
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
    bpy.utils.unregister_class(GEMC_AP_preferences)


if __name__ == "__main__":
    register()
