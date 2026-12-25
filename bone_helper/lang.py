"""Interface language. The source text is Vietnamese; EN holds the English version;
lang_ja.py, lang_ko.py, lang_zh.py and lang_zt.py hold Japanese, Korean, Simplified and
Traditional Chinese."""
import bpy

from .lang_ja import JA
from .lang_ko import KO
from .lang_zh import ZH
from .lang_zt import ZT

EN = {
    # Panels
    "Hãy chọn một Armature": "Select an Armature",
    "Hãy vào Pose Mode": "Switch to Pose Mode",
    "Chọn xương gốc rồi bấm nút": "Select the root bones, then click",
    "Chọn các xương váy rồi bấm nút": "Select the skirt bones, then click",
    "Đang chọn: {name}": "Selected: {name}",
    "Đang chọn: {name} và {n} chuỗi khác": "Selected: {name} and {n} more",
    "Chưa chọn xương nào": "No bone selected",
    "Chọn preset": "Choose preset",
    "Chỉnh xương: {name}": "Bone Settings: {name}",
    "{n} chuỗi": "{n} chains",
    "Vòng {frames} frame, mỗi nhịp {seconds:.1f} giây": "{frames} frame loop, {seconds:.1f} s per swing",
    "Độ dài vòng lặp lấy từ Start đến End của timeline. Mỗi nhịp dài bằng vòng lặp chia cho Số nhịp.\nTăng Số nhịp ở trên thì tóc đung đưa nhanh hơn, giảm thì chậm hơn": "The loop length comes from the timeline Start to End. Each swing is the loop length divided by Swings.\nRaise Swings above to swing faster, lower it to swing slower",
    "Bấm Play (Space) để thấy độ trễ": "Press Play (Space) to see the lag",
    "Gió chung": "Shared wind",
    "Đang gắn: {n} xương": "Attached: {n} bones",
    "Hiện xương MCH": "Show MCH bones",
    "Va chạm": "Collision",
    "Chọn xương đùi, hông, ngực...": "Select thigh, hip, chest bones...",
    "Váy cần Thêm Vật lý để va chạm": "The skirt needs Physic to collide",
    "Màu xương": "Bone Colors",
    "Ngôn ngữ": "Language",
    "Vật lý": "Physic",
    "MCH Váy": "MCH Skirt",
    "Preset": "Preset",
    "Gió": "Wind",
    # Dấu ? trên từng mục
    "Di chuột vào để đọc mục này làm gì. Bấm vào thì hiện cùng nội dung trong một khung": "Hover to read what this section does. Click to show the same text in a box",
    "Chọn ngôn ngữ cho nút, chú thích và thông báo của addon": "Choose the language of the add-on's buttons, tooltips and messages",
    "Ghi chuyển động tóc và váy thành keyframe để xuất sang Unity.\nAction gốc không bị sửa. Tắt Dùng bake để quay về chỉnh tiếp, rồi Bake lại.\nBake xong và thấy ưng thì nhớ đổi tên để lưu lại kết quả. Lần bake sau sẽ tạo bản mới": "Record the hair and skirt motion as keyframes to export to Unity.\nThe original action is not changed. Turn off Use Bake to keep adjusting, then bake again.\nWhen you like the result, remember to rename it to save it. The next bake then makes a new one",
    "Màu cho biết mỗi xương đang được gắn gì: đung đưa, theo đùi/hông, hoặc cả hai.\nBấm vào ô màu để đổi màu": "Colors show what each bone is set up for: swing, follow the thigh/hip, or both.\nClick a swatch to change its color",
    "Đẩy tóc và váy ra ngoài cơ thể để bớt xuyên.\nChọn xương đùi, hông, ngực... rồi bấm Thêm xương đang chọn và chọn Capsule (tay, chân, thân) hoặc Sphere (đầu, hông), sau đó chỉnh Bán kính cho vừa cơ thể": "Push hair and skirt out of the body to reduce clipping.\nSelect thigh, hip, chest bones... click Add Selected Bones and choose Capsule (arms, legs, torso) or Sphere (head, hips), then adjust Radius to fit the body",
    "Làm tóc, hoặc dải váy, đung đưa theo chuyển động, theo gió hoặc lặp vòng (Loop).\nChọn xương gốc của từng chuỗi rồi bấm Thêm Vật lý, sau đó chỉnh bằng preset": "Make hair, or skirt panels, swing with the motion, the wind or in a loop.\nSelect the root bone of each chain, click Add Physic, then adjust with presets",
    "Làm váy xoay theo đùi để chân nhấc lên ít bị xuyên.\nChọn xương đùi trái, đùi phải, hông, rồi chọn các xương váy và bấm Tạo MCH Skirt Rotation": "Make the skirt rotate with the thighs so a raised leg clips less.\nPick the left thigh, right thigh and hip, then select the skirt bones and click Create MCH Skirt Rotation",
    # Buttons
    "Bake": "Bake",
    "Reset": "Reset",
    "Reset All": "Reset All",
    "Thêm xương đang chọn": "Add Selected Bones",
    "Thêm Vật lý": "Add Physic",
    "Bật / Tắt": "On / Off",
    "Gỡ bỏ": "Remove",
    "Gỡ hết": "Remove All",
    "Gỡ xương đang chọn": "Remove Selected Bones",
    "Tạo MCH Skirt Rotation": "Create MCH Skirt Rotation",
    "Gán cho xương đang chọn": "Assign to Selected Bones",
    "Copy giá trị": "Copy Values",
    "Dán mới": "Paste New",
    "Dán đè": "Paste Over",
    "Bake All": "Bake All",
    "Dùng bake": "Use Bake",
    "Tắt Dùng bake để chỉnh": "Turn off Use Bake to edit",
    "Tóc và váy, frame {start} đến {end}": "Hair and skirt, frames {start} to {end}",
    "Tự lấy cả chuỗi con": "Include Child Chain",
    # Settings
    "Tên": "Name",
    "Đổi tên để lưu lại kết quả này": "Rename it to save this result",
    "Nối vòng lặp": "Seamless Loop",
    "Dùng cho clip lặp như đi bộ hoặc idle. Bake chạy lấy đà vài vòng trước khi ghi, nên cuối clip nối khớp với đầu clip. Tắt với động tác chỉ diễn một lần": "For looping clips such as a walk or idle. Baking first runs a few laps to build up momentum, so the end of the clip joins its start. Turn off for one-time motions",
    "Tô màu xương": "Color Bones",
    "Đung đưa": "Swing",
    "Theo đùi / hông": "Follow Thigh / Hip",
    "Cả hai": "Both",
    "Tô màu các xương do addon gắn, thay cho màu xanh lá của constraint. Xương bạn đã tự đặt màu ở Pose được giữ nguyên": "Color the bones set up by the add-on instead of the green constraint color. Bones you colored yourself in Pose are left alone",
    "Xương chỉ gắn Damped Track": "Bones with Damped Track only",
    "Xương váy chỉ đi theo đùi hoặc hông": "Skirt bones that only follow the thighs or hip",
    "Xương váy vừa theo đùi vừa đung đưa": "Skirt bones that follow the thighs and also swing",
    "Bật khối": "Enable",
    "Bán kính": "Radius",
    "Khối va chạm": "Colliders",
    "Hiện khối": "Show",
    "Bật/tắt riêng khối này": "Turn this collider on or off",
    "Capsule": "Capsule",
    "Sphere": "Sphere",
    "Kiểu khối": "Shape",
    "Capsule: viên nang chạy dọc theo xương. Sphere: quả cầu nằm ở giữa xương. Đổi lúc nào cũng được": "Capsule: runs along the bone. Sphere: sits at the middle of the bone. You can change it at any time",
    "Vị trí": "Position",
    "Dời khối khỏi xương. X: trái phải, Y: trước sau, Z: lên xuống, tính theo dáng gốc của nhân vật. Khi xương xoay, khối xoay theo": "Move the collider away from the bone. X: left/right, Y: front/back, Z: up/down, in the character's rest pose. The collider turns with the bone",
    "Độ dày của khối quanh xương. Nên bằng bề dày cơ thể ở chỗ đó": "Thickness of the collider around the bone. Match the thickness of the body there",
    "Đẩy tóc và váy ra ngoài các khối bên dưới. Không xử lý các chuỗi xương chạm nhau": "Push hair and skirt out of the colliders below. Bone chains do not collide with each other",
    "Vẽ các khối va chạm trên viewport. Không có trong ảnh render": "Draw the colliders in the viewport. They do not appear in renders",
    "Thêm khối va chạm cho các xương cơ thể đang chọn (đùi, hông, ngực, vai...)": "Add a collider to each selected body bone (thigh, hip, chest, shoulder...)",
    "Xoá khối va chạm đang chọn trong danh sách": "Remove the collider selected in the list",
    "Hãy chọn xương cơ thể trước: đùi, hông, ngực, vai...": "Select body bones first: thigh, hip, chest, shoulder...",
    "'{name}' là xương tóc hoặc váy. Chỉ chọn xương cơ thể thôi": "'{name}' is a hair or skirt bone. Select body bones only",
    "Các xương đang chọn đã có khối va chạm rồi": "The selected bones already have colliders",
    "Đã thêm {n} khối. Chỉnh bán kính cho vừa cơ thể": "Added {n} colliders. Adjust the radius to fit the body",
    "Chưa chọn khối va chạm nào trong danh sách": "No collider is selected in the list",
    "Độ mạnh": "Strength",
    "Ở gốc": "At Root",
    "Độ cứng": "Stiffness",
    "Giảm đung đưa": "Damping",
    "Trọng lực": "Gravity",
    "Loop": "Loop",
    "Biên độ": "Amplitude",
    "Hướng X": "Direction X",
    "Hướng Y": "Direction Y",
    "Số nhịp": "Swings",
    "Trễ về ngọn": "Tip Delay",
    "Lệch giữa các xương": "Bone Variation",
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
    "Sang hai bên (trục X). 1: đủ biên độ, 0: không đung đưa theo hướng này, -1: đủ biên độ nhưng bắt đầu từ phía ngược lại": "Side to side (X axis). 1: full amplitude, 0: no swing this way, -1: full amplitude starting from the opposite side",
    "Trước sau (trục Y). 1: đủ biên độ, 0: không đung đưa theo hướng này, -1: đủ biên độ nhưng bắt đầu từ phía ngược lại. Khi dùng cả X và Y, ngọn tóc đi theo vòng bầu dục": "Front to back (Y axis). 1: full amplitude, 0: no swing this way, -1: full amplitude starting from the opposite side. With both X and Y the tip moves in an oval",
    "Số lần đung đưa trong một vòng. Luôn là số nguyên nên vòng lặp khít": "Number of swings in one loop. Always a whole number, so the loop is seamless",
    "Ngọn chậm hơn gốc bao nhiêu phần của một nhịp": "How far the tip trails the root, as a fraction of one swing",
    "0: mọi chuỗi xương đung đưa cùng nhịp": "0: all bone chains swing together",
    "Gió thổi tóc nghiêng khỏi dáng gốc bao nhiêu. Tóc dừng lại khi đã xuôi theo chiều gió": "How far the wind bends the hair from its original shape. Hair stops once it points along the wind",
    "Bật: preset này dùng gió chung, chỉnh một lần cho mọi preset đang bật nút này. Tắt: preset này dùng gió riêng của nó": "On: this preset uses the shared wind, set once for every preset that has this on. Off: this preset uses its own wind",
    "Chiều gió thổi tới: 0° về +X, 90° về +Y (ra sau lưng nếu nhân vật nhìn về -Y), -90° về -Y, 180° về -X": "Where the wind blows to: 0° is +X, 90° is +Y (behind a character facing -Y), -90° is -Y, 180° is -X",
    "Dương: gió hất tóc lên. Âm: gió ép tóc xuống": "Positive: wind lifts the hair. Negative: wind presses it down",
    "Hiện mũi tên chỉ hướng gió, luôn vẽ đè lên nhân vật. Mũi tên nằm phía trên các xương mà gió của preset đang chọn thổi vào. Mũi tên dài hơn khi gió mạnh hơn, màu xám khi sức gió bằng 0. Không có trong ảnh render": "Show an arrow for the wind direction, always drawn over the character. The arrow sits above the bones that the selected preset's wind blows on. It is longer when the wind is stronger, and grey at zero strength. It does not appear in renders",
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
    "Chọn mọi xương dùng cùng preset với các xương đang chọn": "Select every bone that uses the same preset as the selected bones",
    "Gắn Damped Track cho các chuỗi xương tóc đang chọn": "Add Damped Track to the selected hair chains",
    "Bật/tắt cả chuỗi tóc. Không chọn xương tóc nào thì áp dụng cho tất cả": "Turn whole hair chains on or off. Applies to all of them when no hair bone is selected",
    "Đưa cả chuỗi về pose lúc mới gắn và xoá đà chuyển động": "Return whole chains to the pose they had when attached and clear their motion",
    "Đưa tất cả xương về pose lúc mới gắn, dù đang chọn xương nào": "Return every bone to the pose it had when attached, whatever is selected",
    "Gỡ constraint và xương MCH do Physics Bone Helper tạo cho tóc": "Remove the hair constraints and MCH bones made by Physics Bone Helper",
    "Preset chuỗi xương này đang dùng. Bấm để đổi": "Preset used by this bone chain. Click to change it",
    "Cho các xương đang chọn (cả chuỗi của chúng) dùng preset đang chọn trong danh sách. Xương chưa có vật lý sẽ được thêm luôn": "Make the selected bones (with their whole chains) use the preset selected in the list. Bones without physics get it added",
    "Thêm preset từ mẫu này": "Add a preset from this template",
    "Nhân đôi preset đang chọn": "Duplicate the selected preset",
    "Xoá preset đang chọn. Các xương đang dùng nó chuyển sang preset đầu danh sách": "Delete the selected preset. Bones using it switch to the first preset in the list",
    "Đưa mọi thông số của preset đang chọn về mặc định": "Set every value of the selected preset back to default",
    "Copy thông số của preset đang chọn vào clipboard, để dán sang rig hoặc file khác": "Copy the selected preset's values to the clipboard, to paste on another rig or in another file",
    "Dán thông số từ clipboard thành một preset mới": "Paste the values from the clipboard as a new preset",
    "Dán thông số từ clipboard đè lên preset đang chọn, giữ nguyên tên": "Paste the values from the clipboard over the selected preset, keeping its name",
    "Lấy xương đang active làm xương này. Đùi bên kia và hông được điền giúp nếu còn trống": "Use the active bone here. The other thigh and the hip are filled in if empty",
    "Tạo xương MCH Skirt Rotation (Deform tắt) và gán đúng các xương váy đang chọn đi theo đùi": "Create the MCH Skirt Rotation bones (Deform off) and make the selected skirt bones follow the thighs",
    "Bật/tắt việc váy xoay theo đùi (váy vẫn theo hông)": "Turn the skirt's thigh rotation on or off (it still follows the hip)",
    "Gỡ phần Physics Bone Helper tạo cho váy": "Remove what Physics Bone Helper made for the skirt",
    "Ghi chuyển động của tóc và váy đang bật thành keyframe, từ Start đến End, trong một bản sao của action gốc. Phần đang tắt giữ keyframe của bản bake dùng gần nhất. Addon hỏi trước khi ghi đè": "Record the hair and skirt parts that are on as keyframes, from Start to End, in a copy of the original action. Parts that are off keep the keyframes of the last used bake. You are asked before anything is replaced",
    "Ghi lại toàn bộ tóc và váy, kể cả phần đang tắt, từ Start đến End trong một bản sao của action gốc. Addon hỏi trước khi ghi đè": "Record all hair and skirt again, including parts that are off, from Start to End in a copy of the original action. You are asked before anything is replaced",
    "Bật: tóc và váy chạy theo bản bake. Tắt: quay về action gốc, tóc và váy tính trực tiếp để chỉnh tiếp. Bản bake vẫn được giữ": "On: the hair and skirt play the bake. Off: back to the original action with live hair and skirt, so you can keep adjusting. The bake is kept",
    "Chọn các xương của chuỗi này": "Select this chain's bones",
    # Messages
    "Ghi đè bản bake?": "Overwrite Bake?",
    "Ghi đè": "Overwrite",
    "Bản '{name}' sẽ bị thay. Muốn giữ nó, hãy huỷ rồi đổi tên": "'{name}' will be replaced. To keep it, cancel and rename it",
    "{n} chuỗi xương dùng preset '{name}', trong đó {new} chuỗi vừa được thêm vật lý": "{n} bone chains now use preset '{name}', {new} of them newly given physics",
    "Hãy chọn một xương có dùng preset trước": "Select a bone that uses a preset first",
    "Đã chọn {n} xương dùng preset '{name}'": "Selected {n} bones using preset '{name}'",
    "Đang dùng bản bake. Hãy tắt Dùng bake trước": "The bake is in use. Turn off Use Bake first",
    "Không có tóc hay váy nào đang bật để bake": "No hair or skirt is turned on to bake",
    "Action này chưa có bản bake. Hãy bấm Bake trước": "This action has no bake yet. Click Bake first",
    "Đã bake {n} xương, frame {start} đến {end}": "Baked {n} bones, frames {start} to {end}",
    "Đã bake {n} xương, frame {start} đến {end}. Giữ {kept} xương đang tắt từ bản bake trước": "Baked {n} bones, frames {start} to {end}. Kept {kept} bones that are off from the previous bake",
    "Phần đang tắt vẫn giữ keyframe cũ": "Parts that are off keep their old keyframes",
    "Cần chọn Armature và ở Pose Mode": "Select an Armature and use Pose Mode",
    "Hãy chọn một Armature trước": "Select an Armature first",
    "Hãy chuyển sang Pose Mode (Ctrl+Tab) rồi thử lại": "Switch to Pose Mode (Ctrl+Tab) and try again",
    "Armature này được link từ file khác nên không thêm/xoá xương được": "This Armature is linked from another file, so bones cannot be added or removed",
    "Chưa chọn xương nào. Hãy chọn xương gốc của từng chuỗi": "No bone selected. Select the root bone of each chain",
    "Xương '{bone}' có {n} nhánh con. Hãy chọn xương gốc của từng chuỗi thay vì xương này": "Bone '{bone}' has {n} child branches. Select the root bone of each chain instead",
    "Armature này chưa có chuỗi tóc nào do Physics Bone Helper tạo": "This Armature has no hair chains made by Physics Bone Helper",
    "Không tìm thấy chuỗi tóc này": "This hair chain was not found",
    "Các xương đang chọn đã được gắn rồi. Dùng Reset hoặc Gỡ bỏ": "The selected bones are already attached. Use Reset or Remove",
    "Đã gắn {chains} chuỗi, {bones} xương": "Attached {chains} chains, {bones} bones",
    "Đã gắn {chains} chuỗi, {bones} xương (bỏ qua {skipped} chuỗi đã gắn)": "Attached {chains} chains, {bones} bones (skipped {skipped} already attached)",
    "Bật {n} chuỗi tóc": "Turned on {n} hair chains",
    "Tắt {n} chuỗi tóc": "Turned off {n} hair chains",
    "Đã reset {n} chuỗi tóc": "Reset {n} hair chains",
    "Đã gỡ {n} chuỗi tóc": "Removed {n} hair chains",
    "Không tìm thấy preset hoặc chuỗi xương này": "This preset or bone chain was not found",
    "Hãy chọn xương muốn gán preset": "Select the bones that should use the preset",
    "{n} chuỗi xương dùng preset '{name}'": "{n} bone chains now use preset '{name}'",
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
    # Average Bone
    "Hãy vào Edit Mode": "Switch to Edit Mode",
    "Chia đều độ dài xương": "Average Bone Length",
    "Chia đều độ dài các xương trong một chuỗi mà vẫn giữ đường cong. Nên làm trước khi Bake.\nVào Edit Mode, chọn các xương nối tiếp nhau (chọn nhiều chuỗi cùng lúc cũng được) rồi bấm nút. Nút này cũng có trong menu chuột phải": "Even out the bone lengths in a chain while keeping its curve. Best done before baking.\nIn Edit Mode, select connected bones (several chains at once is fine), then click the button. It is also in the right-click menu",
    "Chia đều độ dài các xương đang chọn dọc theo chuỗi, giữ nguyên đường cong ban đầu": "Even out the length of the selected bones along each chain, keeping the original curve",
    "Cần chọn Armature và ở Edit Mode": "Select an Armature and use Edit Mode",
    "Hãy chọn ít nhất 2 xương nối tiếp nhau": "Select at least 2 bones in a row",
    "Đã chia đều {n} chuỗi xương": "Evened out {n} bone chains",
}

# Ngôn ngữ không có ở đây (tiếng Việt) thì dùng thẳng câu gốc trong code.
TABLES = {'EN': EN, 'JA': JA, 'KO': KO, 'ZH': ZH, 'ZT': ZT}


def current():
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences.language if addon and addon.preferences else 'VI'


def T(text, **values):
    """Text in the chosen language, with {placeholders} filled in."""
    text = TABLES.get(current(), {}).get(text, text)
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
