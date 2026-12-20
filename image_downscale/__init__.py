# SPDX-License-Identifier: GPL-3.0-or-later
"""Image Downscale: shrink images inside Blender without touching the original.

The result is a separate, packed image datablock that remembers its original.
"Showing" one or the other remaps every user (materials, brushes, editors...)
to it, so the viewport shows exactly what the chosen version looks like.
"""

import math
import os

import bpy
import numpy as np
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy_extras.io_utils import ExportHelper


# ---------------------------------------------------------------- Resampling

def _shrink_rows(src, count):
    """Area-average axis 0 of `src` down to `count` rows."""
    size = src.shape[0]
    if count == size:
        return src
    step = size / count
    out = np.empty((count,) + src.shape[1:], dtype=np.float32)
    for i in range(count):
        start, end = i * step, min((i + 1) * step, size)
        first, last = int(start), min(math.ceil(end - 1e-9), size)
        # Each source row counts by how much of it the output row covers.
        edges = np.arange(first, last + 1, dtype=np.float64).clip(start, end)
        weights = np.diff(edges)
        weights = (weights / weights.sum()).astype(np.float32)
        out[i] = np.tensordot(weights, src[first:last], axes=1)
    return out


def _srgb_to_linear(c):
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(c):
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def resample(pixels, width, height, nearest=False, srgb=False, straight_alpha=False):
    """Return float32 RGBA `pixels` (rows, columns, 4) resized to width x height."""
    rows, cols = pixels.shape[:2]
    if nearest:
        y = ((np.arange(height) + 0.5) * rows / height).astype(np.intp)
        x = ((np.arange(width) + 0.5) * cols / width).astype(np.intp)
        return pixels[y[:, None], x]

    def shrink(array):
        array = _shrink_rows(array, height)
        return _shrink_rows(array.swapaxes(0, 1), width).swapaxes(0, 1)

    if srgb:
        pixels = pixels.copy()
        pixels[..., :3] = _srgb_to_linear(pixels[..., :3])

    out = np.ascontiguousarray(shrink(pixels))
    if straight_alpha and pixels[..., 3].min() < 1.0:
        # Weight color by alpha so hidden colors do not bleed into the edges.
        # Fully transparent areas keep their plain average.
        weighted = shrink(pixels[..., :3] * pixels[..., 3:])
        alpha = out[..., 3:]
        np.divide(weighted, alpha, out=out[..., :3], where=alpha > 1e-6)

    if srgb:
        out[..., :3] = _linear_to_srgb(out[..., :3])
    return out


# ------------------------------------------------------------- Image helpers

def original_of(image):
    """The original of a result image; any other image is its own original."""
    return image.image_downscale.original or image


def result_of(original):
    for image in bpy.data.images:
        if image != original and image.image_downscale.original == original:
            return image
    return None


def unsupported_reason(image):
    if image.type in {'RENDER_RESULT', 'COMPOSITING'}:
        return "Save the render to a file first"
    if image.source == 'TILED':
        return "UDIM images are not supported"
    if image.source not in {'FILE', 'GENERATED'} or image.type == 'MULTILAYER':
        return "Only single images are supported"
    if not (image.size[0] and image.size[1]):
        return "The image has no pixels (missing file?)"
    return None


def target_size(settings, width, height):
    longest = max(width, height)
    if settings.mode == 'PERCENT':
        factor = settings.percent / 100.0
    elif settings.mode == 'PRESET':
        factor = int(settings.preset) / longest
    else:
        factor = settings.custom / longest
    factor = min(factor, 1.0)
    return max(1, round(width * factor)), max(1, round(height * factor))


def read_pixels(image):
    width, height = image.size
    buffer = np.empty(width * height * image.channels, dtype=np.float32)
    image.pixels.foreach_get(buffer)
    buffer = buffer.reshape(height, width, image.channels)
    if image.channels == 4:
        return buffer
    rgba = np.ones((height, width, 4), dtype=np.float32)
    if image.channels < 3:
        rgba[..., :3] = buffer[..., :1]
        if image.channels == 2:
            rgba[..., 3] = buffer[..., 1]
    else:
        rgba[..., :3] = buffer[..., :3]
    return rgba


def swap_users(old, new):
    """Make everything that uses `old` use `new`, keeping the original links."""
    # Remapping would also rewrite our own pointers, so put those back.
    links = [(image, image.image_downscale.original) for image in bpy.data.images
             if image.image_downscale.original]
    views = capture_views(old)
    old.user_remap(new)
    for image, original in links:
        image.image_downscale.original = original
    for image in (old, new):
        image.use_fake_user = True
    restore_views(views, new)


def capture_views(image):
    """Remember what every Image Editor showing `image` is looking at."""
    views = []
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            space = area.spaces.active
            if area.type != 'IMAGE_EDITOR' or space.image != image:
                continue
            region = next(r for r in area.regions if r.type == 'WINDOW')
            center = region.view2d.region_to_view(region.width / 2, region.height / 2)
            views.append((window, area, region, space, space.zoom[0], center, tuple(image.size)))
    return views


def restore_views(views, image):
    """Show `image` at the same on-screen size and position, for a fair comparison."""
    for window, area, region, space, zoom, center, old_size in views:
        space.image = image
        new_size = image.size
        if not (old_size[0] and new_size[0]):
            continue
        with bpy.context.temp_override(window=window, area=area, region=region):
            # Blender remembers a view per image, so center it before panning.
            bpy.ops.image.view_all()
            bpy.ops.image.view_zoom_ratio(ratio=zoom * old_size[0] / new_size[0])
            bpy.ops.image.view_pan(offset=[(center[i] - 0.5) * new_size[i] for i in range(2)])


def write_result(original, settings):
    """Create or refresh the downscaled version of `original`."""
    width, height = target_size(settings, *original.size)
    is_data = original.colorspace_settings.is_data
    pixels = resample(
        read_pixels(original), width, height,
        nearest=settings.filter == 'NEAREST',
        # Byte pixels are stored as-is; float pixels are already scene linear.
        srgb=not original.is_float and original.colorspace_settings.name == 'sRGB',
        straight_alpha=not original.is_float and original.alpha_mode == 'STRAIGHT',
    )

    result = result_of(original)
    if result is None:
        stem = os.path.splitext(original.name)[0]
        result = bpy.data.images.new(
            stem + "_downscaled", width, height, alpha=True, float_buffer=original.is_float)
        # Float color keeps the default (scene linear), matching its pixels.
        if is_data or not original.is_float:
            result.colorspace_settings.name = original.colorspace_settings.name
        result.alpha_mode = original.alpha_mode
        result.image_downscale.original = original
        result.image_downscale.original_fake_user = original.use_fake_user
    elif tuple(result.size) != (width, height):
        result.scale(width, height)

    result.pixels.foreach_set(pixels.ravel())
    result.update()
    result.pack()  # Stored in the .blend, so it survives save, reload and undo.
    return result


# ---------------------------------------------------------------- Properties

class ImageDownscaleLink(bpy.types.PropertyGroup):
    original: PointerProperty(type=bpy.types.Image)
    original_fake_user: BoolProperty()


class ImageDownscaleSettings(bpy.types.PropertyGroup):
    mode: EnumProperty(
        name="Size",
        items=[
            ('PRESET', "Preset", "Pick a common size for the longest edge"),
            ('PERCENT', "Percent", "Scale by a percentage"),
            ('CUSTOM', "Custom", "Type the longest edge in pixels"),
        ],
        default='PRESET',
    )
    preset: EnumProperty(
        name="Longest Edge",
        description="Size of the longest edge. The aspect ratio is kept",
        items=[(str(s), f"{s} px", "") for s in (4096, 2048, 1024, 512, 256, 128)],
        default='1024',
    )
    percent: FloatProperty(
        name="Percent", subtype='PERCENTAGE', default=50.0, min=1.0, max=100.0, precision=0)
    custom: IntProperty(
        name="Longest Edge",
        description="Size of the longest edge. The aspect ratio is kept",
        subtype='PIXEL', default=1024, min=1, max=65536)
    filter: EnumProperty(
        name="Filter",
        items=[
            ('SMOOTH', "Smooth", "Average the pixels. Best for photos and textures"),
            ('NEAREST', "Nearest", "Keep exact pixel values. Best for pixel art and ID masks"),
        ],
        default='SMOOTH',
    )


# ----------------------------------------------------------------- Operators

class _ImageOperator:
    bl_options = {'REGISTER', 'UNDO'}
    needs_result = True

    @classmethod
    def poll(cls, context):
        image = getattr(context.space_data, "image", None)
        if image is None:
            return False
        original = original_of(image)
        if cls.needs_result:
            return result_of(original) is not None
        reason = unsupported_reason(original)
        if reason:
            cls.poll_message_set(reason)
        return reason is None


class IMAGE_OT_downscale(_ImageOperator, bpy.types.Operator):
    bl_idname = "image.downscale"
    bl_label = "Downscale"
    bl_description = ("Create a smaller version and use it everywhere the image is used. "
                      "Always calculated from the original, which is not modified")
    needs_result = False

    def execute(self, context):
        settings = context.scene.image_downscale
        shown = context.space_data.image
        original = original_of(shown)
        if target_size(settings, *original.size) == tuple(original.size):
            self.report({'WARNING'}, "The image is already this size or smaller")
            return {'CANCELLED'}

        context.window.cursor_set('WAIT')
        try:
            views = capture_views(shown)
            result = write_result(original, settings)
            if shown == result:
                restore_views(views, result)
            else:
                swap_users(original, result)
        except MemoryError:
            self.report({'ERROR'}, "Not enough memory to downscale this image")
            return {'CANCELLED'}
        finally:
            context.window.cursor_set('DEFAULT')
        self.report({'INFO'}, "Downscaled {}x{} to {}x{}".format(*original.size, *result.size))
        return {'FINISHED'}


class IMAGE_OT_downscale_compare(_ImageOperator, bpy.types.Operator):
    bl_idname = "image.downscale_compare"
    bl_label = "Compare"
    bl_description = "Switch between the original and the downscaled image, everywhere it is used"

    def execute(self, context):
        shown = context.space_data.image
        original = original_of(shown)
        swap_users(shown, result_of(original) if shown == original else original)
        return {'FINISHED'}


class IMAGE_OT_downscale_revert(_ImageOperator, bpy.types.Operator):
    bl_idname = "image.downscale_revert"
    bl_label = "Revert to Original"
    bl_description = "Go back to the original image and delete the downscaled version"

    def execute(self, context):
        original = original_of(context.space_data.image)
        result = result_of(original)
        fake_user = result.image_downscale.original_fake_user
        swap_users(result, original)
        bpy.data.images.remove(result)
        original.use_fake_user = fake_user
        return {'FINISHED'}


class IMAGE_OT_downscale_save(_ImageOperator, ExportHelper, bpy.types.Operator):
    bl_idname = "image.downscale_save"
    bl_label = "Save Result As..."
    bl_description = "Save the downscaled image to a new file"
    bl_options = {'REGISTER'}

    filename_ext = ""
    check_extension = None
    filter_glob: StringProperty(default="*.png;*.jpg;*.jpeg;*.tga;*.exr", options={'HIDDEN'})

    FORMATS = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.tga': 'TARGA', '.exr': 'OPEN_EXR'}

    def invoke(self, context, event):
        original = original_of(context.space_data.image)
        result = result_of(original)
        path = bpy.path.abspath(original.filepath, library=original.library)
        stem, ext = os.path.splitext(os.path.basename(path) or original.name)
        ext = ext.lower()
        if original.is_float:
            ext = ".exr"
        elif ext not in self.FORMATS or ext == ".exr":
            ext = ".png"
        name = "{}_{}x{}{}".format(stem, *result.size, ext)
        self.filepath = os.path.join(os.path.dirname(path), name)
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        original = original_of(context.space_data.image)
        result = result_of(original)
        path = bpy.path.abspath(self.filepath)
        ext = os.path.splitext(path)[1].lower()
        if ext not in self.FORMATS:
            self.report({'ERROR'}, "Use a .png, .jpg, .tga or .exr file name")
            return {'CANCELLED'}
        source = bpy.path.abspath(original.filepath, library=original.library)
        if source and os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(path)):
            self.report({'ERROR'}, "That is the original file. Choose another name")
            return {'CANCELLED'}

        old_format = result.file_format
        try:
            result.file_format = self.FORMATS[ext]
            result.save(filepath=path, quality=90, save_copy=True)
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        finally:
            result.file_format = old_format
        self.report({'INFO'}, "Saved " + path)
        return {'FINISHED'}


# --------------------------------------------------------------------- Panel

def _memory(image):
    size = image.size[0] * image.size[1] * 4 * (4 if image.is_float else 1)
    return f"{size / 1024 ** 2:.1f} MB"


class IMAGE_PT_downscale(bpy.types.Panel):
    bl_label = "Image Downscale"
    bl_space_type = 'IMAGE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "Downscale"

    def draw(self, context):
        layout = self.layout
        shown = context.space_data.image
        if shown is None:
            layout.label(text="Open an image first", icon='INFO')
            return
        original = original_of(shown)
        reason = unsupported_reason(original)
        if reason:
            layout.label(text=reason, icon='ERROR')
            return

        settings = context.scene.image_downscale
        result = result_of(original)
        width, height = target_size(settings, *original.size)

        layout.row().prop(settings, "mode", expand=True)
        column = layout.column()
        column.use_property_split = True
        column.use_property_decorate = False
        column.prop(settings, settings.mode.lower())
        column.prop(settings, "filter")

        column = layout.column(align=True)
        column.label(text="Original: {} x {}  ({})".format(*original.size, _memory(original)))
        column.label(text=f"New size: {width} x {height}")

        row = layout.row()
        row.scale_y = 1.4
        row.enabled = (width, height) != tuple(original.size)
        row.operator("image.downscale", icon='FULLSCREEN_EXIT',
                     text="Update Result" if result else "Downscale")

        if result is None:
            return
        box = layout.box()
        showing_result = shown == result
        box.label(text="Showing: " + ("Result" if showing_result else "Original"),
                  icon='HIDE_OFF')
        box.label(text="Result: {} x {}  ({})".format(*result.size, _memory(result)))
        box.operator("image.downscale_compare", icon='ARROW_LEFTRIGHT',
                     text="Show Original" if showing_result else "Show Result")
        box.operator("image.downscale_save", icon='FILE_TICK')
        box.operator("image.downscale_revert", icon='LOOP_BACK')


classes = (
    ImageDownscaleLink,
    ImageDownscaleSettings,
    IMAGE_OT_downscale,
    IMAGE_OT_downscale_compare,
    IMAGE_OT_downscale_revert,
    IMAGE_OT_downscale_save,
    IMAGE_PT_downscale,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Image.image_downscale = PointerProperty(type=ImageDownscaleLink)
    bpy.types.Scene.image_downscale = PointerProperty(type=ImageDownscaleSettings)


def unregister():
    del bpy.types.Scene.image_downscale
    del bpy.types.Image.image_downscale
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
