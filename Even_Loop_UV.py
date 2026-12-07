"""
UV Loop Tools
-------------
Bộ operator nhanh cho UV Editor:

- Even Points Between Anchors (MỚI): chọn 1 CHUỖI điểm/cạnh UV (không phân
  nhánh). Tool tự tìm 2 điểm NGOÀI vùng chọn nối tiếp 2 đầu chuỗi làm mốc,
  rồi chia đều các điểm đã chọn giữa 2 mốc. 2 chế độ:
  * Straight Line: kéo các điểm lên đoạn thẳng nối 2 mốc, cách đều nhau.
  * Keep Shape: giữ nguyên hình dạng chuỗi, chỉ làm đều khoảng cách
    (độ dài các cạnh) dọc theo chuỗi.
  Chọn nhiều chuỗi rời nhau cùng lúc cũng được, mỗi chuỗi xử lý riêng.
  Nếu 1 đầu chuỗi không có điểm ngoài để làm mốc (chọn sát biên hoặc đã
  chọn luôn cả mốc), điểm đầu chuỗi đó được dùng làm mốc.
- Even Loop UV: chia đều các edge loop UV giữa 2 mốc (dùng chung thuật toán
  hàng/cột với 3D Length nên chịu được fan tam giác). 2 cách chọn đều OK:
  * Chọn CHỈ các loop cần phân bố -> tool tự tìm 2 loop lân cận NGOÀI
    vùng chọn để làm mốc.
  * Chọn TẤT CẢ (gồm cả 2 loop mốc) -> nếu không tìm được mốc ngoài,
    tool tự dùng 2 loop biên trong selection làm mốc và phân bố phần giữa.
- Distribute Loops by 3D Length: dàn lại lưới UV theo độ dài thật trong
  3D (loop dồn sát ở nếp gấp thì trên UV cũng sát) mà các cột vẫn thẳng
  hàng. Bôi hết lưới cũng được: 2 đầu mỗi hàng được giữ làm mốc. Chịu được
  hàng có fan tam giác (đỉnh fan không làm gộp nhầm cột).
- Center UV Row/Column Between Neighbors: đưa 1 loop UV về giữa 2 loop
  lân cận (trên/dưới hoặc trái/phải).
- Center Valley Points Along UV Chain: canh giữa các điểm degree=2 trên
  1 chuỗi zigzag đã chọn (giữ nguyên các điểm peak).

Cài đặt như addon:
  Edit > Preferences > Add-ons > Install from Disk... > chọn file .py này.

Sử dụng: trong UV Editor, chọn UV cần xử lý > chuột phải > chọn operator
tương ứng. Tuỳ trường hợp có thể cần bật UV Sync Selection.
"""

bl_info = {
    "name": "Even Loop UV",
    "author": "Mirra",
    "version": (1, 6, 2),
    "blender": (4, 2, 0),
    "location": "UV Editor > Right-click menu",
    "description": "Canh giữa và phân bố đều điểm / edge loop trong UV Editor",
    "category": "UV",
}

import bpy
import bmesh
from mathutils import Vector
from collections import defaultdict, deque


def make_uv_select_test(bm, uv_layer, sync):
    """Trả về hàm f(loop) -> bool cho biết UV của loop có đang được chọn.

    Tương thích nhiều phiên bản:
    - Blender 4.x: trạng thái chọn nằm ở BMLoopUV.select (không sync)
      hoặc BMVert.select (sync).
    - Blender 5.x: BMLoopUV.select đã bị bỏ, thay bằng BMLoop.uv_select_vert.
      Ở chế độ sync, nếu bm.uv_select_sync_valid thì UV có selection riêng
      (chọn từng phía đường seam), ngược lại dùng selection của mesh.
    """
    sample = None
    for f in bm.faces:
        sample = f.loops[0]
        break
    new_api = sample is not None and hasattr(sample, "uv_select_vert")
    if new_api:
        if sync and not getattr(bm, "uv_select_sync_valid", False):
            return lambda l: l.vert.select
        return lambda l: l.uv_select_vert
    if sync:
        return lambda l: l.vert.select
    return lambda l: l[uv_layer].select


def visible_faces(bm, sync):
    """Chỉ trả về các face đang HIỆN trong UV Editor.
    - Sync tắt: chỉ face được chọn trong 3D view mới hiện UV.
    - Sync bật: mọi face không bị ẩn.
    UV của face bị ẩn có thể còn trạng thái 'được chọn' cũ; nếu không lọc,
    chúng sẽ bị tính nhầm vào vùng chọn và làm lệch mốc."""
    for f in bm.faces:
        if f.hide or (not sync and not f.select):
            continue
        yield f


class UV_OT_even_points_between_anchors(bpy.types.Operator):
    bl_idname = "uv.even_points_between_anchors"
    bl_label = "Even Points Between Anchors"
    bl_description = (
        "Chia đều các điểm UV trên chuỗi đang chọn giữa 2 điểm mốc NGOÀI "
        "vùng chọn (điểm nối tiếp 2 đầu chuỗi)"
    )
    bl_options = {'REGISTER', 'UNDO'}

    mode: bpy.props.EnumProperty(
        name="Mode",
        items=[
            ('LINE', "Straight Line",
             "Kéo các điểm lên đoạn thẳng nối 2 mốc và chia đều"),
            ('PATH', "Keep Shape",
             "Giữ nguyên hình dạng chuỗi, chỉ chia đều khoảng cách dọc theo chuỗi"),
        ],
        default='LINE',
    )
    min_alignment: bpy.props.FloatProperty(
        name="Min Alignment",
        description=(
            "Độ thẳng hàng tối thiểu (cos góc) để nhận 1 điểm ngoài làm mốc "
            "nối tiếp đầu chuỗi. 0 = lệch tối đa 90°, tăng lên để lọc chặt hơn"
        ),
        default=0.0,
        min=-1.0,
        max=1.0,
    )
    round_precision: bpy.props.IntProperty(
        name="Precision",
        description="Số chữ số thập phân dùng để gộp các UV trùng vị trí",
        default=5,
        min=2,
        max=8,
    )

    @classmethod
    def poll(cls, context):
        return (
            context.mode == 'EDIT_MESH'
            and context.active_object is not None
            and context.active_object.type == 'MESH'
        )

    # ---------- helpers ----------

    @staticmethod
    def _order_chain(comp, adj):
        """Sắp xếp 1 component thành chuỗi tuyến tính. Trả None nếu là vòng kín."""
        start = next((k for k in comp if len(adj[k] & comp) <= 1), None)
        if start is None:
            return None
        order = [start]
        prev, cur = None, start
        while True:
            nxt = [n for n in (adj[cur] & comp) if n != prev]
            if not nxt:
                break
            prev, cur = cur, nxt[0]
            order.append(cur)
        return order if len(order) == len(comp) else None

    def _pick_continuation(self, end, inner, adj, selected, pos):
        """Tìm điểm ngoài vùng chọn nối với `end`, thẳng hàng nhất với
        hướng inner -> end (tức là điểm 'nối tiếp' chuỗi)."""
        d = pos[end] - pos[inner]
        if d.length < 1e-12:
            return None
        d.normalize()
        best, best_dot = None, self.min_alignment
        for c in adj[end]:
            if c in selected:
                continue
            v = pos[c] - pos[end]
            if v.length < 1e-12:
                continue
            dot = d.dot(v.normalized())
            if dot > best_dot:
                best, best_dot = c, dot
        return best

    @staticmethod
    def _sample_polyline(points, dist):
        """Lấy điểm cách đầu polyline 1 khoảng `dist` (đo dọc polyline)."""
        acc = 0.0
        for a, b in zip(points, points[1:]):
            seg = (b - a).length
            if acc + seg >= dist and seg > 1e-12:
                return a.lerp(b, (dist - acc) / seg)
            acc += seg
        return points[-1].copy()

    # ---------- main ----------

    def execute(self, context):
        obj_data = []  # (mesh, bmesh, uv_layer)
        for obj in context.objects_in_mode_unique_data:
            if obj.type != 'MESH':
                continue
            bm = bmesh.from_edit_mesh(obj.data)
            uv_layer = bm.loops.layers.uv.active
            if uv_layer is None:
                continue
            obj_data.append((obj.data, bm, uv_layer))

        if not obj_data:
            self.report({'ERROR'}, "Không có object mesh nào đang Edit có UV map active")
            return {'CANCELLED'}

        sync = context.scene.tool_settings.use_uv_select_sync
        prec = self.round_precision

        # 1 "UV vertex" = cùng mesh vertex + cùng toạ độ UV.
        # Dùng cả mesh vertex trong key để các UV xếp chồng (overlap) của
        # vertex khác nhau KHÔNG bị gộp nhầm thành 1 điểm.
        def key_of(l, uvl):
            uv = l[uvl].uv
            return (l.vert, round(uv.x, prec), round(uv.y, prec))

        loops_of = defaultdict(list)  # key -> [(loop, uv_layer)]
        adj = defaultdict(set)        # key -> các key nối bằng cạnh UV
        selected = set()

        for _me, bm, uvl in obj_data:
            sel_test = make_uv_select_test(bm, uvl, sync)
            for f in visible_faces(bm, sync):
                # Chỉ xét face đang hiện trong UV Editor:
                # không sync -> chỉ face được chọn trong 3D view mới hiện UV.
                if f.hide or (not sync and not f.select):
                    continue
                for l in f.loops:
                    k = key_of(l, uvl)
                    loops_of[k].append((l, uvl))
                    if sel_test(l):
                        selected.add(k)
                    kn = key_of(l.link_loop_next, uvl)
                    if kn != k:
                        adj[k].add(kn)
                        adj[kn].add(k)

        pos = {}
        for k, ll in loops_of.items():
            l, uvl = ll[0]
            pos[k] = l[uvl].uv.copy()

        if not selected:
            self.report({'WARNING'}, "Chưa chọn điểm UV nào")
            return {'CANCELLED'}

        # Tách vùng chọn thành các component liên thông (mỗi cái là 1 chuỗi)
        comps = []
        seen = set()
        for s in selected:
            if s in seen:
                continue
            comp = set()
            q = deque([s])
            seen.add(s)
            while q:
                k = q.popleft()
                comp.add(k)
                for n in adj[k]:
                    if n in selected and n not in seen:
                        seen.add(n)
                        q.append(n)
            comps.append(comp)

        moves = {}
        n_done = n_branch = n_cycle = n_anchor = 0

        for comp in comps:
            if any(len(adj[k] & comp) > 2 for k in comp):
                n_branch += 1
                continue

            if len(comp) == 1:
                # 1 điểm đơn: lấy cặp hàng xóm ngoài đối diện nhau nhất
                (v,) = comp
                cands = [c for c in adj[v] if c not in selected
                         and (pos[c] - pos[v]).length > 1e-12]
                best, best_dot = None, 1.0
                for i in range(len(cands)):
                    for j in range(i + 1, len(cands)):
                        a = (pos[cands[i]] - pos[v]).normalized()
                        b = (pos[cands[j]] - pos[v]).normalized()
                        dot = a.dot(b)
                        if dot < best_dot:
                            best, best_dot = (cands[i], cands[j]), dot
                if best is None:
                    n_anchor += 1
                    continue
                anchor_a, anchor_b = best
                movers = [v]
            else:
                order = self._order_chain(comp, adj)
                if order is None:
                    n_cycle += 1
                    continue
                anchor_a = self._pick_continuation(order[0], order[1], adj, selected, pos)
                anchor_b = self._pick_continuation(order[-1], order[-2], adj, selected, pos)
                movers = list(order)
                # Fallback: đầu nào không có mốc ngoài thì dùng chính điểm đầu đó
                if anchor_a is None:
                    anchor_a = movers.pop(0)
                if anchor_b is None:
                    anchor_b = movers.pop(-1)
                if not movers:
                    n_anchor += 1
                    continue

            pa, pb = pos[anchor_a], pos[anchor_b]
            n = len(movers)

            if self.mode == 'LINE':
                for i, k in enumerate(movers, 1):
                    moves[k] = pa.lerp(pb, i / (n + 1))
            else:  # PATH
                pts = [pa] + [pos[k] for k in movers] + [pb]
                total = sum((b - a).length for a, b in zip(pts, pts[1:]))
                for i, k in enumerate(movers, 1):
                    moves[k] = self._sample_polyline(pts, total * i / (n + 1))
            n_done += 1

        if not moves:
            msgs = []
            if n_branch:
                msgs.append(f"{n_branch} vùng chọn bị phân nhánh")
            if n_cycle:
                msgs.append(f"{n_cycle} vòng kín (không có mốc)")
            if n_anchor:
                msgs.append(f"{n_anchor} chuỗi không đủ mốc")
            self.report(
                {'WARNING'},
                "Không có gì để phân bố" + (": " + ", ".join(msgs) if msgs else ""),
            )
            return {'CANCELLED'}

        for k, new_uv in moves.items():
            for l, uvl in loops_of[k]:
                l[uvl].uv = new_uv

        for me, _bm, _uvl in obj_data:
            bmesh.update_edit_mesh(me)

        skipped = n_branch + n_cycle + n_anchor
        msg = f"Đã chia đều {len(moves)} điểm trên {n_done} chuỗi"
        if skipped:
            msg += f" (bỏ qua {skipped} vùng chọn không hợp lệ)"
        self.report({'INFO'}, msg)
        return {'FINISHED'}


class UV_OT_center_between_neighbors(bpy.types.Operator):
    bl_idname = "uv.center_between_neighbors"
    bl_label = "Center UV Row/Column Between Neighbors"
    bl_description = (
        "Di chuyển edge loop UV đang chọn về đúng điểm giữa của 2 edge "
        "loop lân cận (trên/dưới hoặc trái/phải)"
    )
    bl_options = {'REGISTER', 'UNDO'}

    round_precision: bpy.props.IntProperty(
        name="Precision",
        description="Số chữ số thập phân dùng để gộp các UV trùng vị trí",
        default=5,
        min=2,
        max=8,
    )

    @classmethod
    def poll(cls, context):
        return (
            context.mode == 'EDIT_MESH'
            and context.active_object is not None
            and context.active_object.type == 'MESH'
        )

    def execute(self, context):
        obj = context.active_object
        me = obj.data
        bm = bmesh.from_edit_mesh(me)
        uv_layer = bm.loops.layers.uv.active

        if uv_layer is None:
            self.report({'ERROR'}, "Object không có UV map nào đang active")
            return {'CANCELLED'}

        sync = context.scene.tool_settings.use_uv_select_sync
        prec = self.round_precision

        def key_of(uv):
            return (round(uv.x, prec), round(uv.y, prec))

        # Gom các loop có cùng toạ độ UV thành 1 "UV vertex"
        uv_map = defaultdict(list)
        for f in visible_faces(bm, sync):
            for l in f.loops:
                uv_map[key_of(l[uv_layer].uv)].append(l)

        sel_test = make_uv_select_test(bm, uv_layer, sync)

        def is_selected(loops):
            return any(sel_test(l) for l in loops)

        selected_keys = {k for k, loops in uv_map.items() if is_selected(loops)}

        if len(selected_keys) < 2:
            self.report(
                {'WARNING'},
                "Hãy chọn 1 edge loop UV (2 UV vertex trở lên) trước khi chạy",
            )
            return {'CANCELLED'}

        # Với mỗi UV vertex đang chọn, tìm hàng xóm KHÔNG nằm trong loop đang chọn
        moves = {}
        for key in selected_keys:
            loops = uv_map[key]
            neighbor_positions = []
            seen = set()

            for l in loops:
                for other_l in (l.link_loop_next, l.link_loop_prev):
                    ouv = other_l[uv_layer].uv
                    okey = key_of(ouv)
                    if okey == key or okey in selected_keys or okey in seen:
                        continue
                    seen.add(okey)
                    neighbor_positions.append(Vector(ouv))

            if not neighbor_positions:
                continue  # đầu loop cô lập, không có gì để canh giữa

            if len(neighbor_positions) == 1:
                target = neighbor_positions[0]
            else:
                total = Vector((0.0, 0.0))
                for v in neighbor_positions:
                    total += v
                target = total / len(neighbor_positions)

            moves[key] = target

        if not moves:
            self.report({'WARNING'}, "Không tìm thấy hàng xóm nào để canh giữa")
            return {'CANCELLED'}

        # Áp dụng
        moved_count = 0
        for f in visible_faces(bm, sync):
            for l in f.loops:
                key = key_of(l[uv_layer].uv)
                if key in moves:
                    l[uv_layer].uv = moves[key]
                    moved_count += 1

        bmesh.update_edit_mesh(me)
        self.report({'INFO'}, f"Đã canh giữa {len(moves)} UV vertex ({moved_count} loop)")
        return {'FINISHED'}


class UV_OT_center_chain_valleys(bpy.types.Operator):
    bl_idname = "uv.center_chain_valleys"
    bl_label = "Center Valley Points Along UV Chain"
    bl_description = (
        "Chọn nguyên cả edge loop zigzag (đỉnh + đáy). Các điểm chỉ có "
        "đúng 2 cạnh nối (đáy/valley) sẽ được đưa về đúng trung điểm của "
        "2 hàng xóm liền kề trên cùng loop. Các điểm có 3+ cạnh nối "
        "(đỉnh/peak, có cạnh xuống tường) được giữ nguyên làm mốc."
    )
    bl_options = {'REGISTER', 'UNDO'}

    round_precision: bpy.props.IntProperty(
        name="Precision",
        description="Số chữ số thập phân dùng để gộp các UV trùng vị trí",
        default=5,
        min=2,
        max=8,
    )

    @classmethod
    def poll(cls, context):
        return (
            context.mode == 'EDIT_MESH'
            and context.active_object is not None
            and context.active_object.type == 'MESH'
        )

    def execute(self, context):
        obj = context.active_object
        me = obj.data
        bm = bmesh.from_edit_mesh(me)
        uv_layer = bm.loops.layers.uv.active

        if uv_layer is None:
            self.report({'ERROR'}, "Object không có UV map nào đang active")
            return {'CANCELLED'}

        sync = context.scene.tool_settings.use_uv_select_sync
        prec = self.round_precision

        def key_of(uv):
            return (round(uv.x, prec), round(uv.y, prec))

        # Gom loop theo toạ độ UV, đồng thời gom danh sách hàng xóm (không trùng lặp)
        uv_map = defaultdict(list)
        for f in visible_faces(bm, sync):
            for l in f.loops:
                uv_map[key_of(l[uv_layer].uv)].append(l)

        sel_test = make_uv_select_test(bm, uv_layer, sync)

        def is_selected(loops):
            return any(sel_test(l) for l in loops)

        selected_keys = {k for k, loops in uv_map.items() if is_selected(loops)}

        if not selected_keys:
            self.report({'WARNING'}, "Hãy chọn edge loop UV trước khi chạy")
            return {'CANCELLED'}

        moves = {}
        for key in selected_keys:
            loops = uv_map[key]
            neighbor_keys = set()
            for l in loops:
                for other_l in (l.link_loop_next, l.link_loop_prev):
                    okey = key_of(other_l[uv_layer].uv)
                    if okey != key:
                        neighbor_keys.add(okey)

            # Chỉ xử lý các điểm có ĐÚNG 2 hàng xóm (degree = 2) -> điểm "đáy"
            if len(neighbor_keys) != 2:
                continue

            total = Vector((0.0, 0.0))
            for nk in neighbor_keys:
                total += Vector(nk)
            moves[key] = total / 2.0

        if not moves:
            self.report(
                {'WARNING'},
                "Không tìm thấy điểm degree=2 nào trong vùng chọn để canh giữa",
            )
            return {'CANCELLED'}

        for f in visible_faces(bm, sync):
            for l in f.loops:
                key = key_of(l[uv_layer].uv)
                if key in moves:
                    l[uv_layer].uv = moves[key]

        bmesh.update_edit_mesh(me)
        self.report({'INFO'}, f"Đã canh giữa {len(moves)} điểm valley")
        return {'FINISHED'}


class _LoopDistributeBase:
    """Thuật toán dùng chung cho Even Loop UV và Distribute Loops by 3D Length.

    1. Gom HÀNG (điểm nối nhau bằng cạnh gần song song trục phân bố).
    2. Trên mỗi hàng: giữ 2 đầu (hoặc điểm lân cận ngoài vùng chọn) làm mốc,
       dàn các điểm bên trong (đều nhau hoặc theo độ dài 3D).
    3. Gom CỘT (cạnh vuông góc trục, bỏ qua cạnh của fan tam giác) và cho mỗi
       cột 1 giá trị chung -> lưới thẳng hàng.
    4. Đỉnh fan tam giác: giữ vị trí tương đối giữa các điểm đáy của fan.
    """
    bl_options = {'REGISTER', 'UNDO'}

    axis: bpy.props.EnumProperty(
        name="Axis",
        description="Trục phân bố (Auto = tự dò theo bounding box)",
        items=[
            ('AUTO', 'Auto', 'Tự dò theo bounding box (chiều dài hơn)'),
            ('X', 'X (Horizontal)', 'Dàn theo trục X (loop nằm dọc)'),
            ('Y', 'Y (Vertical)', 'Dàn theo trục Y (loop nằm ngang)'),
        ],
        default='AUTO',
    )
    spacing: bpy.props.EnumProperty(
        name="Spacing",
        items=[
            ('LENGTH', '3D Length',
             'Khoảng cách trên UV tỉ lệ với độ dài cạnh thật trong 3D'),
            ('EVEN', 'Even', 'Các điểm trên mỗi hàng cách đều nhau'),
        ],
        default='LENGTH',
    )
    row_tolerance: bpy.props.FloatProperty(
        name="Row Tolerance",
        description=(
            "Độ dốc tối đa (lệch vuông góc / dọc trục) để 1 cạnh được coi "
            "là nằm trên cùng hàng. Giảm nếu cạnh xiên của tam giác bị nhận "
            "nhầm vào hàng"
        ),
        default=0.3,
        min=0.0,
        max=1.0,
    )
    round_precision: bpy.props.IntProperty(
        name="Precision",
        description="Số chữ số thập phân dùng để gộp các UV trùng vị trí",
        default=5,
        min=2,
        max=8,
    )

    @classmethod
    def poll(cls, context):
        return (
            context.mode == 'EDIT_MESH'
            and context.active_object is not None
            and context.active_object.type == 'MESH'
        )

    def execute(self, context):
        obj_data = []
        for obj in context.objects_in_mode_unique_data:
            if obj.type != 'MESH':
                continue
            bm = bmesh.from_edit_mesh(obj.data)
            uvl = bm.loops.layers.uv.active
            if uvl is None:
                continue
            obj_data.append((obj.data, bm, uvl, obj.matrix_world.copy()))
        if not obj_data:
            self.report({'ERROR'}, "Không có object mesh nào đang Edit có UV map active")
            return {'CANCELLED'}

        sync = context.scene.tool_settings.use_uv_select_sync
        prec = self.round_precision

        def key_of(l, uvl):
            uv = l[uvl].uv
            return (l.vert, round(uv.x, prec), round(uv.y, prec))

        loops_of = defaultdict(list)
        adj = defaultdict(set)
        pos, wpos = {}, {}
        selected = set()

        for _me, bm, uvl, mat in obj_data:
            sel_test = make_uv_select_test(bm, uvl, sync)
            for f in visible_faces(bm, sync):
                if f.hide or (not sync and not f.select):
                    continue
                for l in f.loops:
                    k = key_of(l, uvl)
                    loops_of[k].append((l, uvl))
                    if k not in pos:
                        pos[k] = l[uvl].uv.copy()
                        wpos[k] = mat @ l.vert.co
                    if sel_test(l):
                        selected.add(k)
                    kn = key_of(l.link_loop_next, uvl)
                    if kn != k:
                        adj[k].add(kn)
                        adj[kn].add(k)

        if len(selected) < 2:
            self.report({'WARNING'}, "Hãy chọn vùng lưới UV cần dàn lại")
            return {'CANCELLED'}

        if self.axis == 'AUTO':
            xs = [pos[k].x for k in selected]
            ys = [pos[k].y for k in selected]
            axis = 'X' if (max(xs) - min(xs)) >= (max(ys) - min(ys)) else 'Y'
        else:
            axis = self.axis
        ai = 0 if axis == 'X' else 1
        pi = 1 - ai
        tol = self.row_tolerance

        def d(a, b):
            v = pos[b] - pos[a]
            return v[ai], v[pi]

        def is_row_edge(a, b):
            da, dp = d(a, b)
            return abs(da) > 1e-12 and abs(dp) <= tol * abs(da)

        def is_col_edge(a, b):
            da, dp = d(a, b)
            return abs(dp) > abs(da)

        # ---- 1. Gom HÀNG: các điểm nối nhau bằng cạnh gần song song trục ----
        parent = {k: k for k in selected}

        def find(k):
            while parent[k] != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k

        for a in selected:
            for b in adj[a]:
                if b in selected and is_row_edge(a, b):
                    ra, rb = find(a), find(b)
                    if ra != rb:
                        parent[ra] = rb
        rows = defaultdict(list)
        for k in selected:
            rows[find(k)].append(k)

        # ---- 2. Vị trí mục tiêu trên từng hàng theo độ dài 3D ----
        target = {}
        fixed = set()
        for members in rows.values():
            members.sort(key=lambda k: pos[k][ai])
            chain = list(members)

            def outside_anchor(end, direction):
                best, best_da = None, None
                for c in adj[end]:
                    if c in selected or not is_row_edge(end, c):
                        continue
                    da, _ = d(end, c)
                    if da * direction > 0 and (best is None or abs(da) < best_da):
                        best, best_da = c, abs(da)
                return best

            la = outside_anchor(chain[0], -1)
            ra = outside_anchor(chain[-1], +1)
            if la is not None:
                chain.insert(0, la)
            else:
                fixed.add(chain[0])
            if ra is not None:
                chain.append(ra)
            else:
                fixed.add(chain[-1])

            if len(chain) < 3:
                for k in members:
                    fixed.add(k)
                continue

            if self.spacing == 'EVEN':
                gaps = [1.0] * (len(chain) - 1)
            else:
                gaps = [(wpos[b] - wpos[a]).length for a, b in zip(chain, chain[1:])]
            total = sum(gaps)
            if total < 1e-12:
                continue
            start, end = pos[chain[0]][ai], pos[chain[-1]][ai]
            acc = 0.0
            for i, k in enumerate(chain[1:-1]):
                acc += gaps[i]
                if k in selected and k not in fixed:
                    target[k] = start + (end - start) * acc / total

        # ---- 3. Gom CỘT để các cột vẫn thẳng hàng ----
        # Cạnh (a, b) được nối cột khi a và b là "cặp thẳng hàng nhất" của
        # nhau (mỗi bên chọn hàng xóm dọc có lệch trục nhỏ nhất về phía bên
        # kia). Nhờ vậy:
        # - Đỉnh fan tam giác không kéo nhiều cột gộp làm một.
        # - Điểm đáy dùng chung (đỉnh cột + đỉnh fan cùng nối xuống) vẫn
        #   nối đúng với đỉnh cột thẳng phía trên nó.
        def best_col_neighbor(k, side):
            best, best_da = None, None
            for c in adj[k]:
                if c not in selected or not is_col_edge(k, c):
                    continue
                da, dp = d(k, c)
                if (dp > 0) != side:
                    continue
                if best is None or abs(da) < best_da:
                    best, best_da = c, abs(da)
            return best

        cparent = {k: k for k in selected}

        def cfind(k):
            while cparent[k] != k:
                cparent[k] = cparent[cparent[k]]
                k = cparent[k]
            return k

        for a in selected:
            for side in (True, False):
                b = best_col_neighbor(a, side)
                if b is None or best_col_neighbor(b, not side) != a:
                    continue
                ra_, rb_ = cfind(a), cfind(b)
                if ra_ != rb_:
                    cparent[ra_] = rb_
        cols = defaultdict(list)
        for k in selected:
            cols[cfind(k)].append(k)

        row_of = {}
        for r, members in rows.items():
            for k in members:
                row_of[k] = r

        def col_nbrs(k, side):
            return [c for c in adj[k] if c in selected and is_col_edge(k, c)
                    and ((d(k, c)[1] > 0) == side)]

        # HÀNG FAN: có điểm nối dọc tới >= 2 điểm của 1 hàng ĐÔNG hơn nó.
        # Cách chia của hàng này (ít điểm) không có ý nghĩa với cột, nên mọi
        # điểm trên hàng fan đi theo hàng đáy (ánh xạ ở bước cuối) và không
        # tham gia quyết định vị trí cột.
        irregular = {}  # row root -> phía có hàng đáy
        for r, members in rows.items():
            for k in members:
                for side in (True, False):
                    nb = col_nbrs(k, side)
                    if len(nb) >= 2 and len(rows[row_of[nb[0]]]) > len(members):
                        irregular[r] = side

        remap_side = {}
        for r, side in irregular.items():
            for k in rows[r]:
                if k not in fixed and col_nbrs(k, side):
                    remap_side[k] = side
        # Điểm lẻ không thuộc cột nào nhưng có cạnh dọc tới hàng kề
        for members in cols.values():
            if len(members) != 1:
                continue
            k = members[0]
            if k in fixed or k in remap_side:
                continue
            up, dn = col_nbrs(k, True), col_nbrs(k, False)
            if up or dn:
                remap_side[k] = (len(up) >= len(dn)) if (up and dn) else bool(up)

        moves = {}
        for members in cols.values():
            regular = [k for k in members if k not in remap_side]
            if not regular:
                continue
            fixed_m = [k for k in regular if k in fixed]
            if fixed_m:
                value = sum(pos[k][ai] for k in fixed_m) / len(fixed_m)
            else:
                vals = [target[k] for k in regular if k in target]
                if not vals:
                    continue
                value = sum(vals) / len(vals)
            for k in regular:
                if abs(pos[k][ai] - value) > 1e-9:
                    moves[k] = value

        # Đặt lại đỉnh fan: ánh xạ theo TOÀN BỘ hàng đáy (nội suy từng đoạn
        # giữa 2 điểm đáy kẹp đỉnh fan, theo vị trí cũ -> mới). Ánh xạ đơn
        # điệu nên giữ nguyên thứ tự trên hàng -> tam giác không bị lật.
        def remap_on_row(row_members, x_old):
            pts = sorted(((pos[m][ai], moves.get(m, pos[m][ai])) for m in row_members))
            if not pts:
                return None
            if x_old <= pts[0][0]:
                return x_old + (pts[0][1] - pts[0][0])
            if x_old >= pts[-1][0]:
                return x_old + (pts[-1][1] - pts[-1][0])
            for (o0, n0), (o1, n1) in zip(pts, pts[1:]):
                if o0 <= x_old <= o1:
                    if o1 - o0 < 1e-12:
                        return n0
                    t = (x_old - o0) / (o1 - o0)
                    return n0 + (n1 - n0) * t
            return None

        for k, side in remap_side.items():
            base = [c for c in adj[k]
                    if c in selected and is_col_edge(k, c)
                    and ((d(k, c)[1] > 0) == side)]
            if not base:
                continue
            row_members = rows[find(base[0])]
            value = remap_on_row(row_members, pos[k][ai])
            if value is not None and abs(pos[k][ai] - value) > 1e-9:
                moves[k] = value

        if not moves:
            self.report({'INFO'}, "Không có điểm nào cần dịch chuyển")
            return {'CANCELLED'}

        for k, v in moves.items():
            for l, uvl in loops_of[k]:
                l[uvl].uv[ai] = v

        for me, _bm, _uvl, _mat in obj_data:
            bmesh.update_edit_mesh(me)
        self.report(
            {'INFO'},
            f"Đã dàn {len(moves)} điểm trên {len(rows)} hàng / {len(cols)} cột "
            f"(trục {axis}, {'độ dài 3D' if self.spacing == 'LENGTH' else 'đều'})",
        )
        return {'FINISHED'}


class UV_OT_even_loop_uv(_LoopDistributeBase, bpy.types.Operator):
    bl_idname = "uv.even_loop_uv"
    bl_label = "Even Loop UV"
    bl_description = (
        "Chia đều các loop UV giữa 2 mốc, giữ cột thẳng hàng. Hai đầu mỗi "
        "hàng (hoặc điểm lân cận ngoài vùng chọn) được giữ cố định. Chịu "
        "được hàng có fan tam giác"
    )
    spacing: bpy.props.EnumProperty(
        name="Spacing",
        items=[
            ('EVEN', 'Even', 'Các điểm trên mỗi hàng cách đều nhau'),
            ('LENGTH', '3D Length',
             'Khoảng cách trên UV tỉ lệ với độ dài cạnh thật trong 3D'),
        ],
        default='EVEN',
    )


class UV_OT_loops_by_3d_length(_LoopDistributeBase, bpy.types.Operator):
    bl_idname = "uv.loops_by_3d_length"
    bl_label = "Distribute Loops by 3D Length"
    bl_description = (
        "Dàn lại vị trí các loop trên UV theo độ dài thật trong 3D, giữ "
        "các cột thẳng hàng. Hai đầu mỗi hàng (hoặc điểm lân cận ngoài vùng "
        "chọn) được giữ cố định làm mốc"
    )


class UV_MT_loops_by_3d_length_menu(bpy.types.Menu):
    bl_idname = "UV_MT_loops_by_3d_length_menu"
    bl_label = "Distribute Loops by 3D Length"

    def draw(self, context):
        layout = self.layout
        for ax, txt in (('AUTO', "Auto (Bounding Box)"),
                        ('X', "X axis (Horizontal)"),
                        ('Y', "Y axis (Vertical)")):
            op = layout.operator(UV_OT_loops_by_3d_length.bl_idname, text=txt)
            op.axis = ax


class UV_MT_even_loop_uv_menu(bpy.types.Menu):
    """Submenu cho Even Loop UV: cho phép chọn trục phân bố ngay lúc gọi,
    tránh trường hợp Auto detect sai ở lần chạy đầu tiên."""

    bl_idname = "UV_MT_even_loop_uv_menu"
    bl_label = "Even Loop UV"

    def draw(self, context):
        layout = self.layout
        # Mỗi mục gọi cùng 1 operator nhưng với property axis khác nhau
        op = layout.operator(UV_OT_even_loop_uv.bl_idname, text="Auto (Bounding Box)")
        op.axis = 'AUTO'
        op = layout.operator(UV_OT_even_loop_uv.bl_idname, text="X axis (Horizontal)")
        op.axis = 'X'
        op = layout.operator(UV_OT_even_loop_uv.bl_idname, text="Y axis (Vertical)")
        op.axis = 'Y'


class UV_MT_even_points_menu(bpy.types.Menu):
    """Submenu cho Even Points Between Anchors: chọn chế độ ngay lúc gọi."""

    bl_idname = "UV_MT_even_points_menu"
    bl_label = "Even Points Between Anchors"

    def draw(self, context):
        layout = self.layout
        op = layout.operator(UV_OT_even_points_between_anchors.bl_idname,
                             text="Straight Line")
        op.mode = 'LINE'
        op = layout.operator(UV_OT_even_points_between_anchors.bl_idname,
                             text="Keep Shape")
        op.mode = 'PATH'


def menu_func(self, context):
    layout = self.layout
    layout.separator()
    layout.menu(UV_MT_even_points_menu.bl_idname)
    layout.menu(UV_MT_even_loop_uv_menu.bl_idname)
    layout.menu(UV_MT_loops_by_3d_length_menu.bl_idname)
    layout.operator(UV_OT_center_between_neighbors.bl_idname)
    layout.operator(UV_OT_center_chain_valleys.bl_idname)


_classes = (
    UV_OT_even_points_between_anchors,
    UV_OT_center_between_neighbors,
    UV_OT_center_chain_valleys,
    UV_OT_even_loop_uv,
    UV_MT_even_loop_uv_menu,
    UV_MT_even_points_menu,
    UV_OT_loops_by_3d_length,
    UV_MT_loops_by_3d_length_menu,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.IMAGE_MT_uvs_context_menu.append(menu_func)


def unregister():
    bpy.types.IMAGE_MT_uvs_context_menu.remove(menu_func)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()