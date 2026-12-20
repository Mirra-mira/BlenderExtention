"""Shared helpers. Everything the add-on creates is recognised by these names/marks."""
from contextlib import contextmanager

import bpy

from .lang import T

HAIR_CON = "BoneHelper Hair"
SKIRT_CON = "BoneHelper Skirt"          # + " L" / " R" / " Hip"
MARK = "bone_helper"                    # custom property on pose bones we created
COLL_HAIR = "BH MCH Hair"
COLL_SKIRT = "BH MCH Skirt"


class UserError(Exception):
    """Message that is shown to the user as is."""


def local_matrix(pb, matrix=None):
    """Ma trận local (so với xương cha) ứng với dáng đang thấy, hoặc với `matrix` cho trước."""
    bone, parent = pb.bone, pb.parent
    matrix = pb.matrix if matrix is None else matrix
    if parent is None:
        return bone.convert_local_to_pose(matrix, bone.matrix_local, invert=True)
    return bone.convert_local_to_pose(
        matrix, bone.matrix_local, parent_matrix=parent.matrix,
        parent_matrix_local=parent.bone.matrix_local, invert=True)


def is_ours(pb):
    return pb.get(MARK) is not None


def real_children(pb):
    return [c for c in pb.children if not is_ours(c)]


def ancestors(pb):
    out = []
    while pb.parent:
        pb = pb.parent
        out.append(pb)
    return out


def require_pose_armature(context):
    ob = context.active_object
    if ob is None or ob.type != 'ARMATURE':
        raise UserError(T("Hãy chọn một Armature trước"))
    if ob.mode != 'POSE':
        raise UserError(T("Hãy chuyển sang Pose Mode (Ctrl+Tab) rồi thử lại"))
    return ob


def require_editable(ob):
    if ob.library or ob.data.library or ob.override_library or ob.data.override_library:
        raise UserError(T("Armature này được link từ file khác nên không thêm/xoá xương được"))


def is_visible(pb):
    colls = pb.bone.collections
    return not pb.hide and (not colls or any(c.is_visible_effectively for c in colls))


def selected_bones(ob):
    # Bones in hidden collections stay selected in Blender; the user cannot see them.
    return [pb for pb in ob.pose.bones if pb.select and is_visible(pb) and not is_ours(pb)]


def refresh(context, ob):
    ob.update_tag()
    context.view_layer.update()


@contextmanager
def edit_bones(context, ob):
    """Edit the bones of `ob` only, then restore modes, selection and active bone."""
    view_layer = context.view_layer
    in_mode = [o for o in view_layer.objects if o.type == 'ARMATURE' and o.mode == 'POSE']
    sel_objects = [o for o in view_layer.objects if o.select_get()]
    sel_bones = {o: {pb.name for pb in o.pose.bones if pb.select} for o in in_mode}
    active = ob.data.bones.active.name if ob.data.bones.active else None
    mirror = ob.data.use_mirror_x

    def select_only(objects):
        for o in view_layer.objects:
            if o.select_get() != (o in objects):
                o.select_set(o in objects)

    bpy.ops.object.mode_set(mode='OBJECT')
    select_only([ob])
    view_layer.objects.active = ob
    bpy.ops.object.mode_set(mode='EDIT')
    ob.data.use_mirror_x = False
    try:
        yield ob.data.edit_bones
    finally:
        ob.data.use_mirror_x = mirror
        bpy.ops.object.mode_set(mode='OBJECT')
        select_only(in_mode)
        view_layer.objects.active = ob
        bpy.ops.object.mode_set(mode='POSE')
        select_only(sel_objects)
        for o, names in sel_bones.items():
            for pb in o.pose.bones:
                pb.select = pb.name in names
        if active and active in ob.data.bones:
            ob.data.bones.active = ob.data.bones[active]


def mark_and_collect(ob, names, kind, coll_name):
    """Mark new bones as ours and keep them in one hidden bone collection."""
    coll = ob.data.collections_all.get(coll_name)
    if coll is None:
        coll = ob.data.collections.new(coll_name)
        coll.is_visible = False
    for name in names:
        pb = ob.pose.bones[name]
        pb[MARK] = kind
        for c in list(pb.bone.collections):
            c.unassign(pb.bone)
        coll.assign(pb.bone)


def delete_bones(context, ob, names, coll_name):
    if names:
        with edit_bones(context, ob) as ebs:
            for name in names:
                if name in ebs:
                    ebs.remove(ebs[name])
    coll = ob.data.collections_all.get(coll_name)
    if coll is not None and not coll.bones and not coll.children:
        ob.data.collections.remove(coll)
