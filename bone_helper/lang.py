"""Interface language. The source text is Vietnamese; EN holds the English version."""
import bpy

EN = {
    # Panels
    "Tóc": "Hair",
    "Váy": "Skirt",
    "Hãy chọn một Armature": "Select an Armature",
    "Hãy vào Pose Mode": "Switch to Pose Mode",
    "Chọn xương gốc từng lọn rồi bấm nút": "Select each strand's root bone, then click",
    "Chọn các xương váy rồi bấm nút": "Select the skirt bones, then click",
    "Đang chọn: {name}": "Selected: {name}",
    "Đang chọn: {name} và {n} lọn khác": "Selected: {name} and {n} more",
    "Chưa chọn lọn tóc nào": "No hair strand selected",
    "Chọn preset": "Choose preset",
    "Chỉnh: {name}": "Editing: {name}",
    "{n} lọn": "{n} strands",
    "Vòng {frames} frame, mỗi nhịp {seconds:.1f} giây": "{frames} frame loop, {seconds:.1f} s per swing",
    "Bấm Play (Space) để thấy độ trễ": "Press Play (Space) to see the lag",
    "Gió chung": "Shared wind",
    "Mũi tên": "Arrow",
    "Đang gắn: {n} xương": "Attached: {n} bones",
    "Hiện xương MCH": "Show MCH bones",
    # Buttons
    "Gắn Damped Track": "Add Damped Track",
    "Bật / Tắt": "On / Off",
    "Gỡ bỏ": "Remove",
    "Gỡ hết": "Remove All",
    "Gỡ xương đang chọn": "Remove Selected Bones",
    "Tạo MCH Skirt Rotation": "Create MCH Skirt Rotation",
    "Gán cho lọn đang chọn": "Assign to Selected Strands",
    "Copy giá trị": "Copy Values",
    "Dán mới": "Paste New",
    "Dán đè": "Paste Over",
    "Bake lại": "Bake Again",
    "Dùng bake": "Use Bake",
    "Tắt Dùng bake để chỉnh": "Turn off Use Bake to edit",
    "Tóc và váy, frame {start} đến {end}": "Hair and skirt, frames {start} to {end}",
    "Tự lấy cả chuỗi con": "Include Child Chain",
    # Settings
    "Độ mạnh": "Strength",
    "Ở gốc": "At Root",
    "Độ cứng": "Stiffness",
    "Giảm đung đưa": "Damping",
    "Trọng lực": "Gravity",
    "Loop": "Loop",
    "Biên độ": "Amplitude",
    "Số nhịp": "Swings",
    "Trễ về ngọn": "Tip Delay",
    "Hướng": "Direction",
    "Lệch giữa các lọn": "Strand Variation",
    "Sức gió": "Wind Strength",
    "Hướng gió": "Wind Direction",
    "Hất lên": "Lift",
    "Theo đùi": "Follow Thigh",
    "Phía sau": "Back Side",
    "Rig": "Rig",
    "Đùi trái": "Left Thigh",
    "Đùi phải": "Right Thigh",
    "Hông": "Hip",
    # Setting tooltips
    "Mức Damped Track ảnh hưởng lên cả chuỗi": "How much Damped Track affects the whole chain",
    "Ảnh hưởng ở xương gốc so với ngọn (ngọn luôn 100%)": "Influence at the root bone compared with the tip (the tip is always 100%)",
    "Cao: tóc bật về dáng gốc nhanh. Thấp: mềm, trễ nhiều": "High: springs back quickly. Low: soft, lags more",
    "Cao: dừng nhanh. Thấp: đung đưa lâu": "High: stops quickly. Low: keeps swinging",
    "Kéo tóc xuống. 0 giữ nguyên dáng tóc khi đứng yên": "Pulls the hair down. 0 keeps its shape at rest",
    "Tóc đung đưa theo sóng, lặp liền mạch theo Start/End của scene. Khi bật, lò xo tạm ngưng": "Hair sways in a wave that repeats seamlessly over the scene's Start/End. The springs pause while this is on",
    "Góc lệch tối đa ở ngọn tóc": "Largest swing angle at the tip",
    "Số lần đung đưa trong một vòng. Luôn là số nguyên nên vòng lặp khít": "Number of swings in one loop. Always a whole number, so the loop is seamless",
    "Ngọn chậm hơn gốc bao nhiêu phần của một nhịp": "How far the tip trails the root, as a fraction of one swing",
    "0°: sang hai bên (trục X). 90°: trước sau (trục Y)": "0°: side to side (X axis). 90°: front to back (Y axis)",
    "0: mọi lọn đung đưa cùng nhịp": "0: all strands swing together",
    "Gió thổi tóc nghiêng khỏi dáng gốc bao nhiêu. Tóc dừng lại khi đã xuôi theo chiều gió": "How far the wind bends the hair from its original shape. Hair stops once it points along the wind",
    "Bật/tắt gió cho mọi lọn tóc. Khi tắt, tóc chuyển động như bình thường và sức gió của từng preset vẫn được giữ lại": "Turn the wind on or off for every strand. While off, the hair moves as usual and each preset keeps its wind strength",
    "Chiều gió thổi tới: 0° về +X, 90° về +Y (ra sau lưng nếu nhân vật nhìn về -Y), -90° về -Y, 180° về -X": "Where the wind blows to: 0° is +X, 90° is +Y (behind a character facing -Y), -90° is -Y, 180° is -X",
    "Dương: gió hất tóc lên. Âm: gió ép tóc xuống": "Positive: wind lifts the hair. Negative: wind presses it down",
    "Hiện mũi tên chỉ chiều gió phía trên đầu. Mũi tên dài hơn khi gió của preset đang chỉnh mạnh hơn, màu xám khi sức gió bằng 0. Không có trong ảnh render": "Show an arrow for the wind direction above the head. It is longer when the edited preset has stronger wind, and grey at zero strength. It does not appear in renders",
    "Mức váy xoay theo đùi": "How much the skirt rotates with the thighs",
    "Mức theo đùi của các chuỗi phía sau so với phía trước": "How much the back chains follow the thighs compared with the front ones",
    "Armature chứa xương đùi": "Armature that holds the thigh bones",
    "Chỉ cần khi xương váy chưa là con của hông": "Only needed when the skirt bones are not children of the hip",
    "Chỉ cần chọn xương gốc, các xương con nối tiếp được thêm tự động": "Select only the root bone; the child bones after it are added automatically",
    # Preset templates
    "Mặc định": "Default",
    "Tóc mái": "Bangs",
    "Tóc dài mềm": "Long Soft Hair",
    "Gió nhẹ (Loop)": "Light Breeze (Loop)",
    "Gió mạnh (Loop)": "Strong Wind (Loop)",
    "Thiết lập cũ": "Previous Settings",
    # Button tooltips
    "Gắn Damped Track cho các chuỗi xương tóc đang chọn": "Add Damped Track to the selected hair chains",
    "Bật/tắt cả chuỗi tóc. Không chọn xương tóc nào thì áp dụng cho tất cả": "Turn whole hair chains on or off. Applies to all of them when no hair bone is selected",
    "Đưa cả chuỗi về pose lúc mới gắn và xoá đà chuyển động": "Return whole chains to the pose they had when attached and clear their motion",
    "Đưa tất cả lọn tóc về pose lúc mới gắn, dù đang chọn xương nào": "Return every hair strand to the pose it had when attached, whatever is selected",
    "Gỡ constraint và xương MCH do Physics Bone Helper tạo cho tóc": "Remove the hair constraints and MCH bones made by Physics Bone Helper",
    "Preset lọn tóc này đang dùng. Bấm để đổi": "Preset used by this strand. Click to change it",
    "Cho các lọn có xương đang chọn dùng preset đang chọn trong danh sách": "Make the strands with selected bones use the preset selected in the list",
    "Thêm preset từ mẫu này": "Add a preset from this template",
    "Nhân đôi preset đang chọn": "Duplicate the selected preset",
    "Xoá preset đang chọn. Các lọn đang dùng nó chuyển sang preset đầu danh sách": "Delete the selected preset. Strands using it switch to the first preset in the list",
    "Đưa mọi thông số của preset đang chọn về mặc định": "Set every value of the selected preset back to default",
    "Copy thông số của preset đang chọn vào clipboard, để dán sang rig hoặc file khác": "Copy the selected preset's values to the clipboard, to paste on another rig or in another file",
    "Dán thông số từ clipboard thành một preset mới": "Paste the values from the clipboard as a new preset",
    "Dán thông số từ clipboard đè lên preset đang chọn, giữ nguyên tên": "Paste the values from the clipboard over the selected preset, keeping its name",
    "Lấy xương đang active làm xương này. Đùi bên kia và hông được điền giúp nếu còn trống": "Use the active bone here. The other thigh and the hip are filled in if empty",
    "Tạo xương MCH Skirt Rotation (Deform tắt) và gán đúng các xương váy đang chọn đi theo đùi": "Create the MCH Skirt Rotation bones (Deform off) and make the selected skirt bones follow the thighs",
    "Bật/tắt việc váy xoay theo đùi (váy vẫn theo hông)": "Turn the skirt's thigh rotation on or off (it still follows the hip)",
    "Gỡ phần Physics Bone Helper tạo cho váy": "Remove what Physics Bone Helper made for the skirt",
    "Ghi chuyển động tóc và váy từ Start đến End thành keyframe trong một bản sao của action đang dùng. Action gốc giữ nguyên. Bake lại sẽ thay bản bake cũ": "Record the hair and skirt motion from Start to End as keyframes in a copy of the current action. The original action is kept. Baking again replaces the old bake",
    "Bật: tóc và váy chạy theo bản bake. Tắt: quay về action gốc, tóc và váy tính trực tiếp để chỉnh tiếp. Bản bake vẫn được giữ": "On: the hair and skirt play the bake. Off: back to the original action with live hair and skirt, so you can keep adjusting. The bake is kept",
    "Chọn các xương của lọn tóc này": "Select this strand's bones",
    # Messages
    "Đang dùng bản bake. Hãy tắt Dùng bake trước": "The bake is in use. Turn off Use Bake first",
    "Không có tóc hay váy nào đang bật để bake": "No hair or skirt is turned on to bake",
    "Action này chưa có bản bake. Hãy bấm Bake trước": "This action has no bake yet. Click Bake first",
    "Đã bake {n} xương, frame {start} đến {end}": "Baked {n} bones, frames {start} to {end}",
    "Cần chọn Armature và ở Pose Mode": "Select an Armature and use Pose Mode",
    "Hãy chọn một Armature trước": "Select an Armature first",
    "Hãy chuyển sang Pose Mode (Ctrl+Tab) rồi thử lại": "Switch to Pose Mode (Ctrl+Tab) and try again",
    "Armature này được link từ file khác nên không thêm/xoá xương được": "This Armature is linked from another file, so bones cannot be added or removed",
    "Chưa chọn xương tóc nào. Hãy chọn xương gốc của từng lọn tóc": "No hair bone selected. Select the root bone of each strand",
    "Xương '{bone}' có {n} nhánh con. Hãy chọn xương gốc của từng lọn tóc thay vì xương này": "Bone '{bone}' has {n} child branches. Select the root bone of each strand instead",
    "Armature này chưa có chuỗi tóc nào do Physics Bone Helper tạo": "This Armature has no hair chains made by Physics Bone Helper",
    "Không tìm thấy chuỗi tóc này": "This hair chain was not found",
    "Các xương đang chọn đã được gắn rồi. Dùng Reset hoặc Gỡ bỏ": "The selected bones are already attached. Use Reset or Remove",
    "Đã gắn {chains} chuỗi, {bones} xương": "Attached {chains} chains, {bones} bones",
    "Đã gắn {chains} chuỗi, {bones} xương (bỏ qua {skipped} chuỗi đã gắn)": "Attached {chains} chains, {bones} bones (skipped {skipped} already attached)",
    "Bật {n} chuỗi tóc": "Turned on {n} hair chains",
    "Tắt {n} chuỗi tóc": "Turned off {n} hair chains",
    "Đã reset {n} chuỗi tóc": "Reset {n} hair chains",
    "Đã gỡ {n} chuỗi tóc": "Removed {n} hair chains",
    "Không tìm thấy preset hoặc lọn tóc này": "This preset or strand was not found",
    "Hãy chọn một xương của lọn tóc muốn gán preset": "Select a bone of the strand that should use the preset",
    "{n} lọn dùng preset '{name}'": "{n} strands now use preset '{name}'",
    "Cần giữ lại ít nhất một preset": "At least one preset must remain",
    "Chưa có preset nào": "There is no preset yet",
    "Đã copy preset '{name}'. Sang rig khác rồi bấm Dán": "Copied preset '{name}'. Go to the other rig and paste it",
    "Đã dán preset '{name}'": "Pasted preset '{name}'",
    "Clipboard không có preset của Physics Bone Helper. Hãy bấm Copy giá trị trước": "The clipboard has no Physics Bone Helper preset. Click Copy Values first",
    "Chưa chọn xương váy nào. Hãy chọn các chuỗi xương váy": "No skirt bone selected. Select the skirt chains",
    "Xương '{bone}' là (hoặc chứa) xương đùi/hông '{name}'. Chỉ chọn xương váy thôi": "Bone '{bone}' is (or contains) the thigh/hip bone '{name}'. Select skirt bones only",
    "Không tìm thấy chuỗi xương váy nào trong các xương đang chọn": "No skirt chain found in the selected bones",
    "Không có xương nào đang chọn được gắn theo đùi": "None of the selected bones follow the thighs",
    "Chưa chọn Armature chứa xương đùi (ô 'Rig')": "Choose the Armature with the thigh bones (the 'Rig' field)",
    "Hãy pick đủ xương đùi trái và đùi phải": "Pick both the left and the right thigh bone",
    "Không có xương '{name}' trong '{rig}'. Hãy pick lại đùi/hông": "There is no bone '{name}' in '{rig}'. Pick the thigh/hip again",
    "'{name}' là xương của Physics Bone Helper, hãy pick xương đùi/hông thật": "'{name}' belongs to Physics Bone Helper. Pick the real thigh/hip bone",
    "Đùi trái và đùi phải đang là cùng một xương": "The left and right thigh are the same bone",
    "Hai xương đùi nằm trùng vị trí, không phân được trái/phải": "Both thigh bones are in the same place, so left and right cannot be told apart",
    "Hãy bấm chọn một xương đùi/hông của rig trước": "Click a thigh or hip bone of the rig first",
    "Đã gắn {n} chuỗi váy, nhưng váy chưa theo hông: hãy pick thêm xương Hông rồi bấm lại": "Attached {n} skirt chains, but the skirt does not follow the hip yet: pick the Hip bone and click again",
    "Đã gắn {n} chuỗi váy theo đùi": "{n} skirt chains now follow the thighs",
    "Armature này chưa có váy nào do Physics Bone Helper tạo": "This Armature has no skirt made by Physics Bone Helper",
    "Đã gỡ {n} xương khỏi phần váy": "Removed {n} bones from the skirt setup",
    "Đã gỡ hết phần váy": "Removed the whole skirt setup",
}


def current():
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences.language if addon and addon.preferences else 'VI'


def T(text, **values):
    """Text in the chosen language, with {placeholders} filled in."""
    if current() == 'EN':
        text = EN.get(text, text)
    return text.format(**values) if values else text


class Tip(str):
    """Setting tooltip that remembers its source text."""


def tip(text, shown=None):
    result = Tip(shown or text)
    result.source = text
    return result


def localize(classes):
    """Put setting tooltips in the chosen language. Blender reads them only when a class is
    registered, so call this right before that."""
    for cls in classes:
        for base in cls.__mro__:
            for prop_def in getattr(base, "__annotations__", {}).values():
                keywords = getattr(prop_def, "keywords", {})
                text = keywords.get("description")
                if isinstance(text, Tip):
                    keywords["description"] = tip(text.source, T(text.source))


class Described:
    """Operator tooltip = class docstring, in the chosen language."""

    @classmethod
    def description(cls, context, properties):
        return T(cls.__doc__)


def prop(layout, data, name, **kwargs):
    """layout.prop() with the setting's name in the chosen language."""
    layout.prop(data, name, text=T(data.bl_rna.properties[name].name), **kwargs)
