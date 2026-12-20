bl_info = {
    "name": "Auto Reload Texture",
    "author": "Assistant",
    "version": (1, 0, 0),
    "blender": (3, 0, 0),
    "location": "Image Editor > Sidebar (N) > Image tab",
    "description": "Tự động reload texture khi file ảnh trên đĩa thay đổi (ví dụ khi lưu từ Krita)",
    "category": "Image",
}

import bpy
import os
from bpy.app.handlers import persistent

CHECK_INTERVAL = 0.5  # giây

_last_mtimes = {}


def get_addon_prefs():
    return bpy.context.preferences.addons[__name__].preferences


def get_watched_images():
    prefs = get_addon_prefs()
    names = [n.strip() for n in prefs.watched_names.split(",") if n.strip()]
    if names:
        return [img for img in bpy.data.images if img.name in names]
    return [img for img in bpy.data.images if img.filepath and img.source == 'FILE' and not img.packed_file]


def check_and_reload():
    prefs = get_addon_prefs()
    if not prefs.enabled:
        return None  # dừng timer

    for img in get_watched_images():
        filepath = bpy.path.abspath(img.filepath)
        if not os.path.exists(filepath):
            continue
        mtime = os.path.getmtime(filepath)
        prev = _last_mtimes.get(img.name)
        if prev is None:
            _last_mtimes[img.name] = mtime
            continue
        if mtime != prev:
            _last_mtimes[img.name] = mtime
            img.reload()
            print(f"[Auto Reload Texture] Đã cập nhật: {img.name}")
            for window in bpy.context.window_manager.windows:
                for area in window.screen.areas:
                    if area.type in {'VIEW_3D', 'IMAGE_EDITOR', 'NODE_EDITOR'}:
                        area.tag_redraw()
    return prefs.check_interval


def start_timer():
    if not bpy.app.timers.is_registered(check_and_reload):
        _last_mtimes.clear()
        # persistent=True: nếu không có, Blender tự hủy timer mỗi khi mở file .blend khác
        # -> sau khi mở file, add-on "chết" im lặng và phải Ctrl+R bằng tay.
        bpy.app.timers.register(check_and_reload, first_interval=CHECK_INTERVAL, persistent=True)


def stop_timer():
    if bpy.app.timers.is_registered(check_and_reload):
        bpy.app.timers.unregister(check_and_reload)


class AutoReloadTexturePrefs(bpy.types.AddonPreferences):
    bl_idname = __name__

    enabled: bpy.props.BoolProperty(
        name="Bật Auto Reload",
        description="Tự động reload texture khi file ảnh thay đổi trên đĩa",
        default=True,
        update=lambda self, context: (start_timer() if self.enabled else stop_timer()),
    )
    check_interval: bpy.props.FloatProperty(
        name="Tần suất kiểm tra (giây)",
        default=0.5,
        min=0.1,
        max=10.0,
    )
    watched_names: bpy.props.StringProperty(
        name="Chỉ theo dõi ảnh (tên, cách nhau bởi dấu phẩy)",
        description="Để trống = theo dõi TẤT CẢ ảnh có file thật (không packed)",
        default="",
    )

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "enabled")
        layout.prop(self, "check_interval")
        layout.prop(self, "watched_names")


class IMAGE_PT_auto_reload_panel(bpy.types.Panel):
    bl_label = "Auto Reload Texture"
    bl_space_type = 'IMAGE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "Image"

    def draw(self, context):
        prefs = get_addon_prefs()
        self.layout.prop(prefs, "enabled", text="Auto Reload đang bật" if prefs.enabled else "Auto Reload đang tắt")


# @persistent: nếu không có, Blender gỡ handler này khỏi load_post TRƯỚC khi load file,
# nên nó không bao giờ chạy được để khởi động lại timer.
@persistent
def load_post_handler(dummy):
    prefs = get_addon_prefs()
    if prefs.enabled:
        # Xóa cache mtime của file cũ (tên ảnh có thể trùng giữa các file .blend).
        stop_timer()
        start_timer()


def register():
    bpy.utils.register_class(AutoReloadTexturePrefs)
    bpy.utils.register_class(IMAGE_PT_auto_reload_panel)
    bpy.app.handlers.load_post.append(load_post_handler)
    # Bật ngay khi vừa enable add-on (không cần mở lại file)
    prefs = bpy.context.preferences.addons[__name__].preferences
    if prefs.enabled:
        start_timer()


def unregister():
    stop_timer()
    if load_post_handler in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(load_post_handler)
    bpy.utils.unregister_class(IMAGE_PT_auto_reload_panel)
    bpy.utils.unregister_class(AutoReloadTexturePrefs)


if __name__ == "__main__":
    register()
