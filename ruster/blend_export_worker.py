"""Prepare the isolated export for opening in standard Blender."""
import bpy


def main():
    # The export selection is useful to other formats, but would obscure the
    # entire map with orange outlines when opened in Blender.
    bpy.ops.object.select_all(action='DESELECT')
    bpy.context.view_layer.objects.active = None
    for area in bpy.context.screen.areas:
        if area.type != 'VIEW_3D':
            continue
        space = area.spaces.active
        space.shading.type = 'SOLID'
        space.shading.color_type = 'TEXTURE'
        region = next(r for r in area.regions if r.type == 'WINDOW')
        with bpy.context.temp_override(area=area, region=region):
            bpy.ops.view3d.view_all()
        space.clip_end = max(space.clip_end, 2 * space.region_3d.view_distance)

    bpy.context.preferences.filepaths.save_version = 0
    result = bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath, check_existing=False, compress=True)
    if result != {'FINISHED'}:
        raise RuntimeError('Could not save the standalone Blender scene')


if __name__ == '__main__':
    main()
