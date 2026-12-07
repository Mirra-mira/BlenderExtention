"""
UV Outline Painter — Blender 4.2+ Addon
Paints outlines from selected UV edges onto the active image texture.

Installation:
1. Edit > Preferences > Add-ons > Install...
2. Pick this file (UV_Outline_Painter.py) → Install Add-on
3. Enable the checkbox "UV: UV Outline Painter"

Usage:
1. Open the UV Editor and select the texture you want to paint on
2. Enter Edit Mode on your mesh object and select the edges to outline
3. Press N to open the side panel → "UV Outline Painter" tab
4. Set Color + Thickness (or pick from Palette) → click "Paint Outline from Selected Edges"

Zero external dependencies — uses only numpy (bundled with Blender).
"""

bl_info = {
    "name": "UV Outline Painter",
    "author": "Mirra",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "UV Editor > N-Panel > UV Outline Painter",
    "description": "Paint outlines from selected UV edges onto the active image texture",
    "category": "UV",
}

import bpy
import bmesh
import mathutils
import os

from bpy.props import (
    FloatVectorProperty,
    IntProperty,
    BoolProperty,
    StringProperty,
    PointerProperty,
    EnumProperty,
)
from bpy.types import Panel, Operator, PropertyGroup


# ─── Property Group ────────────────────────────────────────────────────────────
# All settings live on the Scene so they get saved with the .blend file.
class UVOutlineSettings(PropertyGroup):
    color: FloatVectorProperty(
        name="Color",
        description="Outline color",
        subtype='COLOR',
        size=4,
        min=0.0,
        max=1.0,
        default=(1.0, 1.0, 1.0, 1.0), 
    )
    thickness: IntProperty(
        name="Thickness (px)",
        description="Outline stroke thickness in pixels (also used for Erase Selected Edges)",
        default=2,
        min=1,
        max=64,
    )
    brush_size: IntProperty(
        name="Brush Size (px)",
        description="Diameter of the erase brush in pixels",
        default=32,
        min=2,
        max=1024,
    )
    selected_edges_only: BoolProperty(
        name="Selected edges only",
        description="True: only draw selected edges. False: draw every edge of the selected faces",
        default=True,
    )
    auto_save: BoolProperty(
        name="Auto-save file",
        description="Automatically save the texture to disk after painting",
        default=False,
    )
    output_path: StringProperty(
        name="Output path",
        description="Leave empty to overwrite the texture's original file",
        subtype='FILE_PATH',
        default="",
    )
    # Generation counter — bumped every paint/erase. Blender snapshots this int
    # into each undo step, and the undo_post/redo_post handlers use it to detect
    # when the user has stepped past one of our paint operations.
    undo_gen: IntProperty(
        name="Undo generation",
        default=0,
        options={'HIDDEN', 'SKIP_SAVE'},
    )


# ─── Core drawing logic ───────────────────────────────────────────────────────
def get_selected_uv_edges(obj, selected_only=True):
    """Return the list of UV coordinate pairs for the selected edges."""
    if obj.type != 'MESH':
        raise ValueError("Active object must be a mesh.")
    if obj.mode != 'EDIT':
        raise ValueError("Enter Edit Mode before painting.")

    mesh = obj.data
    bm = bmesh.from_edit_mesh(mesh)
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    uv_layer = bm.loops.layers.uv.active
    if uv_layer is None:
        raise ValueError("Mesh has no UV map. Unwrap it first.")

    uv_sync = bpy.context.scene.tool_settings.use_uv_select_sync
    uv_edges = set()

    for face in bm.faces:
        if not face.select:
            continue
        loops = face.loops
        n = len(loops)
        for i in range(n):
            l0 = loops[i]
            l1 = loops[(i + 1) % n]

            if selected_only:
                if uv_sync:
                    selected = l0.edge.select
                else:
                    selected = l0[uv_layer].select_edge
                if not selected:
                    continue

            uv0 = tuple(l0[uv_layer].uv)
            uv1 = tuple(l1[uv_layer].uv)
            key = tuple(sorted([uv0, uv1]))
            uv_edges.add(key)

    return [(mathutils.Vector(k[0]), mathutils.Vector(k[1])) for k in uv_edges]


def uv_to_pixel(uv, width, height):
    """UV (0..1) → pixel coord in Blender's bottom-up numpy pixel array."""
    px = int(uv.x * width)
    py = int(uv.y * height)
    return px, py


def _sample_brush_falloff_lut(n_samples=256):
    """Sample the active brush's falloff curve into a strength LUT.

    Index 0 = center (strength ~1), index N-1 = edge (strength ~0).
    Returns None when no brush/curve available → callers should use hard edge.
    """
    import numpy as np
    paint = bpy.context.tool_settings.image_paint if bpy.context.tool_settings else None
    if paint is None or paint.brush is None:
        return None
    cm = paint.brush.curve
    if cm is None:
        return None
    cm.initialize()  # required before evaluate() to build the internal LUT
    curve = cm.curves[0]
    # NOTE: evaluate() lives on CurveMapping, not on CurveMap. Signature is
    # cm.evaluate(curve, x). Calling curve.evaluate(x) raises AttributeError.
    xs = np.linspace(0.0, 1.0, n_samples)
    lut = np.array([cm.evaluate(curve, float(x)) for x in xs], dtype=np.float32)
    return np.clip(lut, 0.0, 1.0)


def _stamp_disc_np(pixels_np, cx, cy, radius, color_rgba01, falloff_lut, is_erase):
    """Stamp one filled disc onto a numpy pixel array, modulated by falloff.

    pixels_np    : (h, w, 4) float32, mutated in place.
    color_rgba01 : (r, g, b, a) 0..1 — ignored when is_erase=True.
    falloff_lut  : (N,) float32 LUT (0=center, N-1=edge) or None for hard edge.
    is_erase     : True → destination-out (pixel *= 1-strength).
                   False → source-over paint (pixel = lerp(pixel, color, strength*alpha)).
    """
    import numpy as np
    h, w = pixels_np.shape[:2]
    y_min = max(0, cy - radius)
    y_max = min(h, cy + radius + 1)
    x_min = max(0, cx - radius)
    x_max = min(w, cx + radius + 1)
    if y_min >= y_max or x_min >= x_max:
        return

    ys = np.arange(y_min, y_max)[:, None]
    xs = np.arange(x_min, x_max)[None, :]
    dist2 = (xs - cx) ** 2 + (ys - cy) ** 2
    mask = dist2 <= radius * radius
    if not np.any(mask):
        return

    sub = pixels_np[y_min:y_max, x_min:x_max]

    if falloff_lut is None:
        strength = mask.astype(np.float32)
    else:
        dist = np.sqrt(dist2.astype(np.float32))
        normalized = np.clip(dist / max(radius, 1), 0.0, 1.0)
        n = falloff_lut.shape[0]
        indices = np.clip((normalized * (n - 1)).astype(np.int32), 0, n - 1)
        strength = falloff_lut[indices] * mask  # zero outside disc

    if is_erase:
        factor = (1.0 - strength)[..., None]
        sub *= factor
    else:
        # Source-over paint: pre-multiply strength by color alpha, then lerp RGB.
        # Alpha builds up via max() — matches Blender's native brush accumulation.
        s = strength * color_rgba01[3]
        s3 = s[..., None]
        color_rgb = np.array(color_rgba01[:3], dtype=np.float32).reshape(1, 1, 3)
        sub[..., :3] = sub[..., :3] * (1.0 - s3) + color_rgb * s3
        sub[..., 3] = np.maximum(sub[..., 3], s)


def _paint_line_np(pixels_np, x0, y0, x1, y1, radius, color_rgba01, falloff_lut, is_erase):
    """Stamp a chain of discs along the line (x0,y0)→(x1,y1)."""
    import math
    length = int(math.hypot(x1 - x0, y1 - y0))
    spacing = max(1, radius // 2)
    steps = max(1, length // spacing)
    for i in range(steps + 1):
        t = i / steps if steps > 0 else 0.0
        cx = int(round(x0 + (x1 - x0) * t))
        cy = int(round(y0 + (y1 - y0) * t))
        _stamp_disc_np(pixels_np, cx, cy, radius, color_rgba01, falloff_lut, is_erase)


def _save_image_native(image, output_path=""):
    """Save a Blender image to disk as PNG (RGBA) without external deps.

    Uses scene's render.image_settings for format control, restoring the
    previous values on exit. Path priority: explicit output_path > image's
    own filepath > cwd of the .blend file.
    """
    if output_path:
        path = bpy.path.abspath(output_path)
    elif image.filepath:
        path = bpy.path.abspath(image.filepath)
    else:
        blend_path = bpy.data.filepath
        folder = os.path.dirname(blend_path) if blend_path else os.path.expanduser("~")
        path = os.path.join(folder, f"{image.name}_outlined.png")

    scene = bpy.context.scene
    img_settings = scene.render.image_settings
    orig_format = img_settings.file_format
    orig_color_mode = img_settings.color_mode
    try:
        img_settings.file_format = 'PNG'
        img_settings.color_mode = 'RGBA'
        image.save_render(path)
    finally:
        img_settings.file_format = orig_format
        img_settings.color_mode = orig_color_mode
    return path


# ─── Undo integration with Blender's global stack ─────────────────────────────
# Blender's undo (bpy.ops.ed.undo_push) does NOT snapshot Image.pixels when
# edited from Python. To make Ctrl+Z / Ctrl+Shift+Z behave naturally
# (interleaved with vertex drags, selections, etc.), we bridge as follows:
#
#   1. Every paint/erase bumps `settings.undo_gen` (Blender snapshots this int
#      into the undo step because it's a registered property on the Scene).
#   2. We store per-gen pixel snapshots (BEFORE and AFTER) in module memory.
#   3. bpy.ops.ed.undo_push(message=...) registers the step in Blender's stack.
#   4. undo_post / redo_post handlers read the current settings.undo_gen (which
#      Blender has just reverted/re-applied) and diff against `_current_gen` to
#      figure out which paint steps were crossed. They then restore pixels
#      from the appropriate before/after snapshots.
#
# Result: Ctrl+Z undoes the most recent action of ANY kind. If it happens to
# be a paint, our handler restores pixels; otherwise Blender does its thing.
_paint_entries = {}         # gen (int) -> {'image_name': str, 'before': uint8 np, 'after': uint8 np}
_current_gen = 0            # latest gen currently reflected in image pixels
_MAX_UNDO_ENTRIES = 20      # cap RAM: 4 bytes/pixel × 2 snapshots × N images


def _capture_pixels_uint8(image):
    """Read image.pixels into a (h, w, 4) uint8 numpy array. Returns None if invalid."""
    import numpy as np
    if image is None:
        return None
    w, h = image.size
    if w <= 0 or h <= 0:
        return None
    buf = np.empty(w * h * 4, dtype=np.float32)
    image.pixels.foreach_get(buf)
    return (buf * 255.0).clip(0, 255).astype(np.uint8).reshape((h, w, 4))


def _apply_pixels_uint8(image, snapshot):
    """Write a uint8 (h, w, 4) snapshot back into image.pixels."""
    if image is None or snapshot is None:
        return
    arr = snapshot.astype('float32') / 255.0
    image.pixels.foreach_set(arr.ravel())
    image.update()


def _refresh_active_brush_erase(image):
    """If the brush-erase modal is running on `image`, refresh its working copy
    so the next stroke doesn't start from stale pixel data."""
    import numpy as np
    inst = globals().get('UV_OT_brush_erase', None)
    inst = getattr(inst, '_instance', None) if inst is not None else None
    if inst is not None and inst._image == image:
        w, h = image.size
        buf = np.empty(w * h * 4, dtype=np.float32)
        image.pixels.foreach_get(buf)
        inst._pixels = buf.reshape((h, w, 4))


def _record_paint(scene, image, before_np, after_np, message):
    """Register a paint entry and push a matching Blender undo step.

    MUST be called AFTER pixels have been mutated. `before_np` is the snapshot
    taken BEFORE mutation; `after_np` is the snapshot taken AFTER.
    """
    global _current_gen
    if image is None or before_np is None or after_np is None:
        return
    settings = getattr(scene, 'uv_outline_settings', None)
    if settings is None:
        return

    new_gen = _current_gen + 1
    _paint_entries[new_gen] = {
        'image_name': image.name,
        'before': before_np,
        'after': after_np,
    }
    # Cap history to avoid unbounded RAM growth
    while len(_paint_entries) > _MAX_UNDO_ENTRIES:
        del _paint_entries[min(_paint_entries.keys())]
    _current_gen = new_gen

    # Set the tracked gen BEFORE undo_push so Blender snapshots this state.
    settings.undo_gen = new_gen
    try:
        bpy.ops.ed.undo_push(message=f"{message} #{new_gen}")
    except RuntimeError as e:
        print(f"[UV Outline Painter] undo_push failed: {e}")


def _paint_selected_edges(operator, context, is_erase):
    """Shared paint/erase pass over the selected UV edges.

    Returns a Blender operator result set ({'FINISHED'}, {'CANCELLED'}, ...).
    When is_erase is True the fill color is fully transparent (0, 0, 0, 0);
    otherwise it uses the configured outline color.
    """
    import numpy as np

    settings = context.scene.uv_outline_settings
    obj = context.active_object
    img = context.space_data.image

    try:
        uv_edges = get_selected_uv_edges(obj, settings.selected_edges_only)
    except ValueError as e:
        operator.report({'ERROR'}, str(e))
        return {'CANCELLED'}

    if not uv_edges:
        operator.report({'WARNING'}, "No UV edges selected.")
        return {'CANCELLED'}

    w, h = img.size
    if w <= 0 or h <= 0:
        operator.report({'ERROR'}, "Active image has no pixel data.")
        return {'CANCELLED'}

    # Snapshot pixels BEFORE mutation so we can restore them on undo.
    before_np = _capture_pixels_uint8(img)

    # Load pixels into a float working array (Blender stores bottom-up, matching UV Y).
    pixels = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(pixels)
    pixels = pixels.reshape((h, w, 4))

    # Falloff LUT from the active brush's curve (None → hard edge fallback).
    falloff_lut = _sample_brush_falloff_lut()
    color_rgba01 = (0.0, 0.0, 0.0, 0.0) if is_erase else tuple(settings.color)
    radius = max(1, settings.thickness // 2)

    for uv0, uv1 in uv_edges:
        x0, y0 = uv_to_pixel(uv0, w, h)
        x1, y1 = uv_to_pixel(uv1, w, h)
        _paint_line_np(pixels, x0, y0, x1, y1, radius, color_rgba01, falloff_lut, is_erase)

    # Push the mutated array back into the Blender image.
    img.pixels.foreach_set(pixels.ravel())
    img.update()

    # Snapshot pixels AFTER mutation + register a Blender undo step. From here
    # on, Ctrl+Z / Ctrl+Shift+Z at the Blender level will trigger our undo/redo
    # handler which reads settings.undo_gen and restores pixels accordingly.
    after_np = _capture_pixels_uint8(img)
    label = "UV Outline Erase Edges" if is_erase else "UV Outline Paint"
    _record_paint(context.scene, img, before_np, after_np, label)

    verb = "Erased" if is_erase else "Painted"
    msg = f"{verb} {len(uv_edges)} edges on '{img.name}'"
    if settings.auto_save:
        try:
            path = _save_image_native(img, settings.output_path)
            msg += f" · saved to {path}"
        except Exception as e:
            operator.report({'ERROR'}, f"Failed to save file: {e}")
            return {'CANCELLED'}

    operator.report({'INFO'}, msg)
    return {'FINISHED'}


# ─── Operators ─────────────────────────────────────────────────────────────────
class UV_OT_new_palette(Operator):
    bl_idname = "uv_outline.new_palette"
    bl_label = "New Palette"
    bl_description = "Create a new palette and assign it as the active one"

    def execute(self, context):
        # Create palette datablock + assign to image_paint so template_ID auto-switches to it
        palette = bpy.data.palettes.new(name="Palette")
        context.tool_settings.image_paint.palette = palette
        return {'FINISHED'}


class UV_OT_swap_brush_colors(Operator):
    """Swap the primary/secondary brush colors."""
    bl_idname = "uv_outline.swap_brush_colors"
    bl_label = "Swap Colors"
    bl_description = "Swap primary and secondary brush colors"

    @classmethod
    def poll(cls, context):
        # Restrict to the Image Editor so the X shortcut doesn't hijack
        # X-for-delete elsewhere. Brush existence is handled in execute().
        space = context.space_data
        return space is not None and space.type == 'IMAGE_EDITOR'

    def execute(self, context):
        paint = context.tool_settings.image_paint if context.tool_settings else None
        if paint is None:
            self.report({'WARNING'}, "Image Paint settings unavailable")
            return {'CANCELLED'}
        brush = paint.brush
        if brush is None:
            # Auto-assign the first available image paint brush so X still works
            # on fresh scenes where no brush is active yet.
            for b in bpy.data.brushes:
                if getattr(b, 'use_paint_image', False):
                    paint.brush = b
                    brush = b
                    break
        if brush is None:
            self.report({'WARNING'}, "No image paint brush available to swap")
            return {'CANCELLED'}
        primary = tuple(brush.color)
        brush.color = tuple(brush.secondary_color)
        brush.secondary_color = primary
        return {'FINISHED'}


class UV_OT_set_falloff(Operator):
    """Set the active image-paint brush's falloff curve to a preset shape.

    We do this directly (mutating brush.curve.points) instead of calling
    bpy.ops.brush.curve_preset because the built-in operator resolves its
    target brush via `paint_settings(C)->brush`, which in the UV Editor
    context can silently point to a different brush than the one we sample
    in _sample_brush_falloff_lut. Direct mutation removes that ambiguity.
    """
    bl_idname = "uv_outline.set_falloff"
    bl_label = "Set Brush Falloff"
    bl_description = "Set the brush falloff curve to the chosen preset"
    bl_options = {'REGISTER', 'UNDO'}

    shape: EnumProperty(
        name="Shape",
        items=[
            ('CONSTANT', "Constant", "Flat strength — hard edge"),
            ('SMOOTH', "Smooth", "Smooth falloff from center to edge"),
        ],
        default='SMOOTH',
    )

    def execute(self, context):
        paint = context.tool_settings.image_paint if context.tool_settings else None
        if paint is None or paint.brush is None or paint.brush.curve is None:
            self.report({'WARNING'}, "No active brush curve to modify")
            return {'CANCELLED'}
        cm = paint.brush.curve
        curve = cm.curves[0]

        # Reduce point count to exactly 2 endpoints (Blender curves have
        # a minimum of 2, so we can't go below).
        while len(curve.points) > 2:
            curve.points.remove(curve.points[len(curve.points) - 1])

        if self.shape == 'CONSTANT':
            # Both endpoints at y=1 with straight (VECTOR) handles →
            # strength stays at 1 across the whole radius.
            curve.points[0].location = (0.0, 1.0)
            curve.points[1].location = (1.0, 1.0)
            curve.points[0].handle_type = 'VECTOR'
            curve.points[1].handle_type = 'VECTOR'
        else:  # SMOOTH
            # (0,1) → (1,0) with AUTO handles gives a soft S-shape curve.
            curve.points[0].location = (0.0, 1.0)
            curve.points[1].location = (1.0, 0.0)
            curve.points[0].handle_type = 'AUTO'
            curve.points[1].handle_type = 'AUTO'

        cm.update()  # rebuild the internal LUT so evaluate() returns fresh values
        return {'FINISHED'}


def _edge_op_poll(context):
    obj = context.active_object
    if obj is None or obj.type != 'MESH' or obj.mode != 'EDIT':
        return False
    sima = context.space_data
    return sima and sima.type == 'IMAGE_EDITOR' and sima.image is not None


class UV_OT_draw_outline(Operator):
    bl_idname = "uv_outline.draw"
    bl_label = "Paint Outline from Selected Edges"
    bl_description = "Paint an outline onto the active texture from the selected UV edges"
    # No UNDO flag: undo is pushed manually inside _paint_selected_edges so it
    # captures the image pixel snapshot (a plain UNDO flag doesn't).
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return _edge_op_poll(context)

    def execute(self, context):
        return _paint_selected_edges(self, context, is_erase=False)


class UV_OT_erase_edge(Operator):
    bl_idname = "uv_outline.erase_edge"
    bl_label = "Erase Selected Edges"
    bl_description = "Erase along the selected UV edges using the current Thickness (fills with transparent)"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return _edge_op_poll(context)

    def execute(self, context):
        return _paint_selected_edges(self, context, is_erase=True)


def _brush_cursor_draw(op, context):
    """GPU overlay: circle following the mouse cursor showing brush size."""
    import gpu
    from gpu_extras.batch import batch_for_shader
    import math

    # Only draw in the area this operator was invoked from
    if context.area != op._area:
        return
    img = op._image
    if img is None:
        return

    settings = context.scene.uv_outline_settings
    v2d = context.region.view2d
    img_w = img.size[0]
    if img_w <= 0:
        return

    # Convert brush diameter (in image pixels) to region pixels via view2d zoom.
    # region_radius_px = |view_to_region(uv + uv_radius) - view_to_region(uv)|
    uv_radius = (settings.brush_size / 2.0) / img_w
    cx_px, cy_px = op._cursor
    ux, uy = v2d.region_to_view(cx_px, cy_px)
    rx, _ry = v2d.view_to_region(ux + uv_radius, uy, clip=False)
    region_radius = max(1.0, abs(rx - cx_px))

    segments = 48
    coords = [
        (cx_px + math.cos(2.0 * math.pi * i / segments) * region_radius,
         cy_px + math.sin(2.0 * math.pi * i / segments) * region_radius)
        for i in range(segments + 1)
    ]

    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    batch = batch_for_shader(shader, 'LINE_STRIP', {"pos": coords})
    gpu.state.blend_set('ALPHA')
    gpu.state.line_width_set(2.0)
    shader.bind()
    shader.uniform_float("color", (1.0, 0.3, 0.3, 0.9))
    batch.draw(shader)
    gpu.state.line_width_set(1.0)
    gpu.state.blend_set('NONE')


class UV_OT_brush_erase(Operator):
    bl_idname = "uv_outline.brush_erase"
    bl_label = "Brush Erase"
    bl_description = (
        "Enter brush erase mode. LMB drag to erase. "
        "F to resize (drag right = larger, drag left = smaller, "
        "hold Shift for fine control, LMB to confirm). "
        "Press ESC or RMB to exit"
    )

    # Class-level pointer to the currently running modal instance (if any).
    # A second click on the panel button uses this to request the running modal
    # to exit cleanly, instead of starting a second modal.
    _instance = None

    @classmethod
    def poll(cls, context):
        sima = context.space_data
        return (
            sima
            and sima.type == 'IMAGE_EDITOR'
            and sima.mode == 'UV'
            and sima.image is not None
        )

    @classmethod
    def is_running(cls):
        return cls._instance is not None

    def invoke(self, context, event):
        # Second click on the panel button while a modal is already running:
        # ask that modal to exit. The timer we install below ensures the stop
        # gets picked up on the next tick.
        if UV_OT_brush_erase._instance is not None:
            UV_OT_brush_erase._instance._stop_requested = True
            return {'FINISHED'}

        import numpy as np

        img = context.space_data.image
        w, h = img.size
        if w <= 0 or h <= 0:
            self.report({'ERROR'}, "Active image has no pixel data.")
            return {'CANCELLED'}

        self._image = img
        self._area = context.area
        self._width = w
        self._height = h
        # Working copy of the pixel data; we mutate this and push back to the image.
        self._pixels = np.array(img.pixels[:], dtype=np.float32).reshape((h, w, 4))
        # Snapshot at session start — the whole modal counts as ONE undo entry.
        # We register it via _record_paint on _finish() if any stroke was made.
        self._session_before = _capture_pixels_uint8(img)
        self._session_dirty = False
        self._cursor = (event.mouse_region_x, event.mouse_region_y)
        self._painting = False
        self._last_pixel = None
        self._dirty = False
        self._stop_requested = False

        # Brush falloff LUT — sampled from brush.curve at each stroke start.
        # None means "no brush/curve" and _stamp_circle falls back to hard erase.
        self._falloff_lut = None

        # F-resize state
        self._resizing = False
        self._resize_start_x = 0
        self._resize_start_size = 0
        self._resize_shift = False  # Shift held → fine speed (1x vs 3x)

        self._handle = bpy.types.SpaceImageEditor.draw_handler_add(
            _brush_cursor_draw, (self, context), 'WINDOW', 'POST_PIXEL'
        )
        # Periodic tick so external stop requests are noticed even when idle.
        self._timer = context.window_manager.event_timer_add(0.1, window=context.window)
        UV_OT_brush_erase._instance = self

        context.window_manager.modal_handler_add(self)
        # Redraw the panel so the toggle button flips to its "Exit" label.
        for region in context.area.regions:
            region.tag_redraw()
        return {'RUNNING_MODAL'}

    def _get_window_region(self):
        """Return the WINDOW region of the invocation area, or None."""
        if self._area is None:
            return None
        for region in self._area.regions:
            if region.type == 'WINDOW':
                return region
        return None

    def _mouse_over_window(self, event):
        """(in_window, region_x, region_y) using event's global mouse coords.

        We rely on event.mouse_x / event.mouse_y (screen-global) rather than
        context.region.type, because in a modal operator context.region is not
        always the region the cursor is currently over — the check against the
        WINDOW region's bounds is authoritative.
        """
        region = self._get_window_region()
        if region is None:
            return False, 0, 0
        if (region.x <= event.mouse_x < region.x + region.width and
                region.y <= event.mouse_y < region.y + region.height):
            return True, event.mouse_x - region.x, event.mouse_y - region.y
        return False, 0, 0

    def modal(self, context, event):
        settings = context.scene.uv_outline_settings

        # External stop request — cleanup on next tick and finish.
        if self._stop_requested:
            self._finish(context)
            return {'FINISHED'}

        if event.type == 'TIMER':
            return {'RUNNING_MODAL'}

        if event.type == 'MOUSEMOVE':
            if self._resizing:
                # Drag right = larger, drag left = smaller. Uses GLOBAL mouse X
                # so the delta stays consistent even if the cursor crosses out
                # of the image window into the panel/header during the drag.
                # Speed: 3x by default, 1x while Shift is held (fine control).
                # Re-anchor when Shift state toggles so the brush size doesn't
                # jump — the drag continues smoothly at the new speed.
                if event.shift != self._resize_shift:
                    self._resize_shift = event.shift
                    self._resize_start_x = event.mouse_x
                    self._resize_start_size = settings.brush_size
                multiplier = 1 if event.shift else 3
                delta = (event.mouse_x - self._resize_start_x) * multiplier
                settings.brush_size = max(2, min(1024, self._resize_start_size + delta))
                context.area.tag_redraw()
                return {'RUNNING_MODAL'}

            in_win, rx, ry = self._mouse_over_window(event)
            if in_win:
                self._cursor = (rx, ry)
                if self._painting:
                    self._paint_stroke(rx, ry)
                context.area.tag_redraw()
            return {'RUNNING_MODAL'}

        # F: enter resize mode. Blocked while painting or already resizing.
        # Only when hovering the image WINDOW region so it doesn't hijack F elsewhere.
        if event.type == 'F' and event.value == 'PRESS':
            in_win, _rx, _ry = self._mouse_over_window(event)
            if not self._resizing and not self._painting and in_win:
                self._resizing = True
                self._resize_start_x = event.mouse_x  # global for stable delta
                self._resize_start_size = settings.brush_size
                self._resize_shift = event.shift  # baseline for Shift-toggle re-anchor
                context.area.tag_redraw()
                return {'RUNNING_MODAL'}
            return {'PASS_THROUGH'}

        if event.type == 'LEFTMOUSE':
            # LMB confirms the new brush size and exits resize mode.
            if self._resizing:
                if event.value == 'PRESS':
                    self._resizing = False
                    context.area.tag_redraw()
                return {'RUNNING_MODAL'}

            # Only consume LMB when it lands inside the image WINDOW region.
            # Anything else (N-panel Exit button, header, other editors) must
            # PASS_THROUGH so the underlying widgets receive the click.
            in_win, rx, ry = self._mouse_over_window(event)
            if not in_win:
                return {'PASS_THROUGH'}

            if event.value == 'PRESS':
                # Refresh falloff LUT at stroke start so mid-modal brush curve
                # changes (user tweaks the curve widget) take effect on the
                # NEXT stroke without needing to re-enter the modal.
                self._refresh_falloff_lut()
                self._painting = True
                self._last_pixel = None
                self._session_dirty = True
                self._paint_stroke(rx, ry)
            else:
                self._painting = False
                self._last_pixel = None
                self._commit()
            return {'RUNNING_MODAL'}

        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            # ESC/RMB in resize mode cancels the resize (restores original size).
            if self._resizing:
                settings.brush_size = self._resize_start_size
                self._resizing = False
                context.area.tag_redraw()
                return {'RUNNING_MODAL'}
            self._finish(context)
            return {'FINISHED'}

        # Block Ctrl+Z / Ctrl+Shift+Z inside the modal — mid-session Blender
        # undo would revert image pixels while our working copy (self._pixels)
        # still holds the old data, corrupting subsequent strokes. Users must
        # exit the modal (ESC/RMB) before undoing.
        if event.type == 'Z' and event.value == 'PRESS' and event.ctrl:
            return {'RUNNING_MODAL'}

        return {'PASS_THROUGH'}

    def _paint_stroke(self, region_x, region_y):
        """Stamp filled circles along the segment from the last position to here.

        region_x/y are WINDOW-region-relative pixel coordinates. We look up
        the WINDOW region ourselves rather than trusting context.region, since
        the modal may receive events dispatched from other regions.
        """
        region = self._get_window_region()
        if region is None:
            return
        v2d = region.view2d
        uv_x, uv_y = v2d.region_to_view(region_x, region_y)
        # Image pixel array is stored bottom-up in Blender, matching UV Y directly.
        cx = int(uv_x * self._width)
        cy = int(uv_y * self._height)
        radius = max(1, bpy.context.scene.uv_outline_settings.brush_size // 2)

        if self._last_pixel is None:
            self._stamp_circle(cx, cy, radius)
        else:
            lx, ly = self._last_pixel
            dx = cx - lx
            dy = cy - ly
            # Ensure overlap between consecutive stamps so fast drags stay continuous
            spacing = max(1, radius // 2)
            steps = max(1, int(max(abs(dx), abs(dy)) / spacing))
            for i in range(1, steps + 1):
                t = i / steps
                self._stamp_circle(int(lx + dx * t), int(ly + dy * t), radius)

        self._last_pixel = (cx, cy)
        self._dirty = True
        # Live update so the user sees the erasure as they drag
        self._image.pixels.foreach_set(self._pixels.ravel())
        self._image.update()

    def _refresh_falloff_lut(self):
        """Cache the active brush's falloff LUT for the upcoming stroke.

        Called at each stroke start so mid-modal brush curve tweaks take
        effect on the next stroke without needing to re-enter the modal.
        """
        self._falloff_lut = _sample_brush_falloff_lut()

    def _stamp_circle(self, cx, cy, radius):
        """Erase a disc using the shared numpy stamp with falloff.

        Delegates to _stamp_disc_np — no brush curve available means hard
        erase (backwards compatible); otherwise the strength profile follows
        the sampled falloff LUT.
        """
        _stamp_disc_np(
            self._pixels, cx, cy, radius,
            (0.0, 0.0, 0.0, 0.0), self._falloff_lut, is_erase=True,
        )

    def _commit(self):
        """Flush working pixels to the Blender image + optional save.

        Undo registration for the whole modal session happens in _finish() via
        _record_paint — this method just pushes pixels + saves.
        """
        if not self._dirty:
            return
        self._image.pixels.foreach_set(self._pixels.ravel())
        self._image.update()

        settings = bpy.context.scene.uv_outline_settings
        if settings.auto_save:
            try:
                _save_image_native(self._image, settings.output_path)
            except Exception as e:
                print(f"[UV Outline Painter] Auto-save after brush erase failed: {e}")
        self._dirty = False

    def _finish(self, context):
        if self._handle is not None:
            bpy.types.SpaceImageEditor.draw_handler_remove(self._handle, 'WINDOW')
            self._handle = None
        if getattr(self, '_timer', None) is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
        self._commit()

        # Register the whole modal session as ONE undo entry (before = pixels
        # at invoke, after = pixels now). Only if any stroke actually happened.
        if self._session_dirty and self._session_before is not None:
            after_np = _capture_pixels_uint8(self._image)
            _record_paint(
                context.scene, self._image,
                self._session_before, after_np,
                "UV Outline Brush Erase",
            )

        UV_OT_brush_erase._instance = None
        # Refresh the panel so the button flips back from "Exit" to "Brush Erase".
        if context.area is not None:
            for region in context.area.regions:
                region.tag_redraw()


# ─── UI Panel ──────────────────────────────────────────────────────────────────
class UV_PT_outline_panel(Panel):
    bl_label = "UV Outline Painter"
    bl_idname = "UV_PT_outline_painter"
    bl_space_type = 'IMAGE_EDITOR'
    bl_region_type = 'UI'
    bl_category = 'UV Outline Painter'

    @classmethod
    def poll(cls, context):
        # Show the panel in the UV mode of the Image Editor (UV Editor)
        sima = context.space_data
        return sima and sima.type == 'IMAGE_EDITOR' and sima.mode == 'UV'

    def draw(self, context):
        layout = self.layout
        settings = context.scene.uv_outline_settings
        sima = context.space_data
        img = sima.image

        # ─ Image info ─
        box = layout.box()
        box.label(text="Active Image:", icon='IMAGE_DATA')
        if img:
            row = box.row()
            row.label(text=img.name, icon='CHECKMARK')
            box.label(text=f"{img.size[0]} x {img.size[1]} px")
        else:
            box.label(text="(No image selected)", icon='ERROR')

        layout.separator()

        # ─ Outline settings ─
        col = layout.column(align=True)
        col.label(text="Outline Settings:", icon='BRUSH_DATA')

        paint = context.tool_settings.image_paint
        brush = paint.brush if paint else None

        if brush is not None:
            # Native Blender color picker (wheel + value slider), driven by
            # brush.color. _color_sync_tick mirrors brush.color <-> settings.color.
            col.template_color_picker(brush, "color", value_slider=True)
            row = col.row(align=True)
            row.prop(brush, "color", text="")
            row.prop(brush, "secondary_color", text="")
            row.separator()
            row.operator("uv_outline.swap_brush_colors", icon='FILE_REFRESH', text="")
        else:
            # Fallback if there's no active brush yet (rare)
            col.prop(settings, "color", text="Color")

        col.prop(settings, "thickness")

        layout.separator()

        # ─ Palette (shared with the Image Paint tool's palette) ─
        # Clicking a swatch propagates into the outline Color via brush.color
        # (see _color_sync_tick at the bottom of this file).
        col = layout.column(align=True)
        col.label(text="Palette:", icon='COLOR')
        col.template_ID(paint, "palette", new="uv_outline.new_palette")
        if paint.palette:
            col.template_palette(paint, "palette", color=True)

        layout.separator()

        # ─ Falloff (brush.curve — only affects brush erase, not edge erase) ─
        # Two most-used presets only, kept flat (no collapse) for quick access.
        if brush is not None and brush.curve is not None:
            fcol = layout.column(align=True)
            fcol.label(text="Falloff:")
            prow = fcol.row(align=True)
            prow.operator("uv_outline.set_falloff", icon='NOCURVE', text="Constant").shape = 'CONSTANT'
            prow.operator("uv_outline.set_falloff", icon='SMOOTHCURVE', text="Smooth").shape = 'SMOOTH'

            layout.separator()

        # ─ Auto save ─
        layout.prop(settings, "auto_save")
        if settings.auto_save:
            layout.prop(settings, "output_path", text="")

        layout.separator()

        # ─ Paint button + status ─
        obj = context.active_object
        in_edit_mesh = obj and obj.type == 'MESH' and obj.mode == 'EDIT'

        row = layout.row()
        row.scale_y = 1.3
        row.enabled = bool(in_edit_mesh and img)
        row.operator("uv_outline.draw", icon='BRUSH_DATA')

        layout.separator()

        # ─ Erase ─
        box = layout.box()
        box.label(text="Erase:", icon='TRASH')

        # Edge erase: mirrors Paint, disabled when not in Edit Mode
        row = box.row()
        row.enabled = bool(in_edit_mesh and img)
        row.operator("uv_outline.erase_edge", icon='X')

        # Brush erase: modal. Once entered, the modal captures LMB so the
        # button below can't act as an exit toggle — exit is ESC or RMB only.
        col = box.column(align=True)
        col.prop(settings, "brush_size")
        row = col.row()
        row.enabled = bool(img) and not UV_OT_brush_erase.is_running()
        row.operator("uv_outline.brush_erase", icon='BRUSH_DATA')
        if UV_OT_brush_erase.is_running():
            col.label(text="Brush Erase active — press ESC or RMB to exit", icon='INFO')
        else:
            col.label(text="LMB drag · F to resize (right=bigger, left=smaller)", icon='INFO')
            col.label(text="Hold Shift while resizing for fine control", icon='BLANK1')
            col.label(text="ESC or RMB to exit", icon='BLANK1')

        # ─ Status hints ─
        if not in_edit_mesh:
            layout.label(text="Enter Edit Mode for edge paint/erase", icon='INFO')
        elif not img:
            layout.label(text="Open a texture in the UV Editor", icon='INFO')


# ─── Color auto-sync (brush.color <-> settings.color, palette -> both) ────────
# brush.color drives the visible color picker widget in the panel. We keep
# settings.color (source of truth for the paint operator) in lockstep with it.
# The palette is watched as a fallback in case a click on template_palette
# in the UV Editor context doesn't propagate to brush.color on its own.
_last_synced_brush_color = None
_last_synced_palette_color = None
_brush_color_initialized = False


def _color_sync_tick():
    global _last_synced_brush_color, _last_synced_palette_color, _brush_color_initialized
    try:
        paint = bpy.context.tool_settings.image_paint if bpy.context.tool_settings else None
        if paint is None:
            return 0.15

        scene = bpy.context.scene
        settings = getattr(scene, "uv_outline_settings", None) if scene else None
        brush = paint.brush
        palette = paint.palette

        # On the very first tick after (re)load, push settings.color into
        # brush.color so the color picker widget starts showing the saved
        # outline color instead of the brush's default.
        if not _brush_color_initialized and brush is not None and settings is not None:
            s = settings.color
            brush.color = (s[0], s[1], s[2])
            _last_synced_brush_color = (s[0], s[1], s[2])
            _brush_color_initialized = True

        # brush.color -> settings.color (widget/palette/X-swap all end up here)
        if brush is not None:
            c = brush.color
            current_b = (c[0], c[1], c[2])
            if _last_synced_brush_color is None:
                _last_synced_brush_color = current_b
            elif current_b != _last_synced_brush_color:
                if settings is not None:
                    settings.color = (c[0], c[1], c[2], settings.color[3])
                _last_synced_brush_color = current_b

        # palette active color -> brush.color + settings.color (fallback path)
        if palette is not None and palette.colors.active is not None:
            c = palette.colors.active.color
            current_p = (c[0], c[1], c[2])
            if _last_synced_palette_color is None:
                _last_synced_palette_color = current_p
            elif current_p != _last_synced_palette_color:
                if settings is not None:
                    settings.color = (c[0], c[1], c[2], settings.color[3])
                if brush is not None:
                    brush.color = current_p
                    _last_synced_brush_color = current_p
                _last_synced_palette_color = current_p
        else:
            _last_synced_palette_color = None
    except Exception as e:
        # Timers should never raise — log and keep polling.
        print(f"[UV Outline] color sync tick failed: {e}")
    return 0.15


# ─── Register ──────────────────────────────────────────────────────────────────
classes = (
    UVOutlineSettings,
    UV_OT_new_palette,
    UV_OT_swap_brush_colors,
    UV_OT_set_falloff,
    UV_OT_draw_outline,
    UV_OT_erase_edge,
    UV_OT_brush_erase,
    UV_PT_outline_panel,
)


# Handler bridging Blender's global undo/redo with our per-gen pixel snapshots.
# Registered on both undo_post and redo_post (same body — the direction of
# travel is inferred from `settings.undo_gen` vs. `_current_gen`).
from bpy.app.handlers import persistent  # noqa: E402


@persistent
def _uv_outline_undo_post(scene, *_args):
    global _current_gen
    settings = getattr(scene, 'uv_outline_settings', None)
    if settings is None:
        return
    target_gen = settings.undo_gen
    if target_gen == _current_gen:
        return

    if target_gen < _current_gen:
        # UNDO direction: for every reverted gen, apply the 'before' snapshot.
        # Iterating high-to-low means the OLDEST 'before' wins per image (dict
        # overwrite), which is the correct final state after multi-step undo.
        pending = {}
        for g in range(_current_gen, target_gen, -1):
            entry = _paint_entries.get(g)
            if entry is None:
                continue
            pending[entry['image_name']] = entry['before']
        for image_name, snapshot in pending.items():
            image = bpy.data.images.get(image_name)
            _apply_pixels_uint8(image, snapshot)
            _refresh_active_brush_erase(image)
    else:
        # REDO direction: apply the NEWEST 'after' per image. Iterating
        # low-to-high with dict overwrite gives us exactly that.
        pending = {}
        for g in range(_current_gen + 1, target_gen + 1):
            entry = _paint_entries.get(g)
            if entry is None:
                continue
            pending[entry['image_name']] = entry['after']
        for image_name, snapshot in pending.items():
            image = bpy.data.images.get(image_name)
            _apply_pixels_uint8(image, snapshot)
            _refresh_active_brush_erase(image)

    _current_gen = target_gen


@persistent
def _uv_outline_load_post(_dummy):
    """After loading a .blend, reset in-memory state and sync gen counter."""
    global _current_gen
    _paint_entries.clear()
    scene = bpy.context.scene if bpy.context else None
    settings = getattr(scene, 'uv_outline_settings', None) if scene else None
    _current_gen = settings.undo_gen if settings is not None else 0


def register():
    global _last_synced_brush_color, _last_synced_palette_color, _brush_color_initialized, _current_gen
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.uv_outline_settings = PointerProperty(type=UVOutlineSettings)

    _last_synced_brush_color = None
    _last_synced_palette_color = None
    _brush_color_initialized = False
    _paint_entries.clear()
    _current_gen = 0

    if not bpy.app.timers.is_registered(_color_sync_tick):
        bpy.app.timers.register(_color_sync_tick, first_interval=0.15, persistent=True)

    if _uv_outline_undo_post not in bpy.app.handlers.undo_post:
        bpy.app.handlers.undo_post.append(_uv_outline_undo_post)
    if _uv_outline_undo_post not in bpy.app.handlers.redo_post:
        bpy.app.handlers.redo_post.append(_uv_outline_undo_post)
    if _uv_outline_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_uv_outline_load_post)


def unregister():
    if _uv_outline_undo_post in bpy.app.handlers.undo_post:
        bpy.app.handlers.undo_post.remove(_uv_outline_undo_post)
    if _uv_outline_undo_post in bpy.app.handlers.redo_post:
        bpy.app.handlers.redo_post.remove(_uv_outline_undo_post)
    if _uv_outline_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_uv_outline_load_post)

    if bpy.app.timers.is_registered(_color_sync_tick):
        bpy.app.timers.unregister(_color_sync_tick)
    del bpy.types.Scene.uv_outline_settings
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
