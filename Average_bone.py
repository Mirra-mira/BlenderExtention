bl_info = {
    "name": "Average Bone Length",
    "author": "chinhdatmola",
    "version": (1, 0, 0),
    "blender": (3, 0, 0),
    "location": "View3D > Right-Click Context Menu (Armature Edit Mode)",
    "description": "Evenly redistribute the length of selected bones along a chain while preserving the original curve shape",
    "category": "Rigging",
}

import bpy


# ---------------------------------------------------------------------
# Helper: split the selection into separate linear chains
# ---------------------------------------------------------------------
def find_chains(selected_set):
    """
    Split the current selection (which may be a branching tree or several
    disjoint strands) into separate linear chains. Whenever a branch point
    is encountered (a bone with multiple selected children), the current
    chain ends there, and each selected child becomes the start of a new chain.
    """
    def selected_children(bone):
        return [c for c in bone.children if c in selected_set]

    # A chain starts at any bone whose parent is NOT in the selection,
    # or whose parent IS in the selection but has more than one selected child (branching).
    chain_starts = []
    for b in selected_set:
        parent = b.parent
        if parent not in selected_set:
            chain_starts.append(b)
        elif len(selected_children(parent)) > 1:
            chain_starts.append(b)

    chains = []
    for start in chain_starts:
        chain = [start]
        current = start
        while True:
            children = selected_children(current)
            if len(children) != 1:
                break
            current = children[0]
            chain.append(current)
        chains.append(chain)

    return chains


# ---------------------------------------------------------------------
# Helper: evenly redistribute bone lengths in one chain, preserving the curve
# ---------------------------------------------------------------------
def resample_chain_preserve_curve(chain):
    """Evenly redistribute bone lengths within a single chain while keeping the original curve shape."""
    n = len(chain)
    if n < 2:
        return False  # chain has only one bone, nothing to redistribute

    # Original polyline points along the bone chain
    points = [chain[0].head.copy()]
    for bone in chain:
        points.append(bone.tail.copy())

    seg_lengths = []
    total_length = 0.0
    for i in range(len(points) - 1):
        d = (points[i + 1] - points[i]).length
        seg_lengths.append(d)
        total_length += d

    if total_length == 0:
        return False

    new_segment_length = total_length / n

    def point_on_polyline_at_distance(target_dist):
        remaining = target_dist
        for i in range(len(seg_lengths)):
            if remaining <= seg_lengths[i] or i == len(seg_lengths) - 1:
                if seg_lengths[i] == 0:
                    return points[i + 1].copy()
                t = max(0.0, min(1.0, remaining / seg_lengths[i]))
                return points[i].lerp(points[i + 1], t)
            remaining -= seg_lengths[i]
        return points[-1].copy()

    new_points = [point_on_polyline_at_distance(k * new_segment_length) for k in range(n + 1)]
    new_points[0] = points[0]
    new_points[-1] = points[-1]

    for i, bone in enumerate(chain):
        bone.head = new_points[i]
        bone.tail = new_points[i + 1]
        # Keep the original roll unchanged

    return True


# ---------------------------------------------------------------------
# Operator: run the full even-redistribution process
# ---------------------------------------------------------------------
class ARMATURE_OT_average_bone_length(bpy.types.Operator):
    """Evenly redistribute the length of selected bones along a chain (preserves curvature)"""
    bl_idname = "armature.average_bone_length"
    bl_label = "Average Bone Length"
    bl_description = "Evenly redistribute the length of selected bones along a chain while preserving the original curve"
    bl_options = {'REGISTER', 'UNDO'}  # enable Undo (Ctrl+Z) and the Redo panel (F9)

    @classmethod
    def poll(cls, context):
        # Only allow running on an Armature in Edit Mode
        obj = context.object
        return obj is not None and obj.type == 'ARMATURE' and obj.mode == 'EDIT'

    def execute(self, context):
        obj = context.object
        ebones = obj.data.edit_bones
        selected = [b for b in ebones if b.select]

        if len(selected) < 2:
            self.report({'WARNING'}, "Please select at least 2 bones (multiple strands are allowed).")
            return {'CANCELLED'}

        selected_set = set(selected)
        chains = find_chains(selected_set)

        processed = 0
        skipped = 0
        for chain in chains:
            if resample_chain_preserve_curve(chain):
                processed += 1
            else:
                skipped += 1

        # Report result to the Blender status bar
        self.report(
            {'INFO'},
            f"Processed {processed} chain(s). Skipped {skipped}. Total detected: {len(chains)}."
        )
        return {'FINISHED'}


# ---------------------------------------------------------------------
# Menu: append the operator to the Armature Edit Mode right-click context menu
# ---------------------------------------------------------------------
def draw_menu_item(self, context):
    # `self` here is the menu being drawn (VIEW3D_MT_armature_context_menu)
    self.layout.separator()
    self.layout.operator(
        ARMATURE_OT_average_bone_length.bl_idname,
        icon='MOD_LENGTH',
    )


# ---------------------------------------------------------------------
# Register / unregister the addon
# ---------------------------------------------------------------------
classes = (
    ARMATURE_OT_average_bone_length,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    # Append the new item to the bottom of the Armature Edit Mode right-click menu
    bpy.types.VIEW3D_MT_armature_context_menu.append(draw_menu_item)


def unregister():
    # Remove the menu item before unregistering the class
    bpy.types.VIEW3D_MT_armature_context_menu.remove(draw_menu_item)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


# Allow running directly from Blender's Text Editor for quick testing
if __name__ == "__main__":
    register()
