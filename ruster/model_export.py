"""Export disposable realized copies; protected Rust libraries stay read-only."""
from contextlib import contextmanager
import hashlib
from pathlib import Path
import subprocess
import tempfile
import bpy
from mathutils import Matrix
from .model_geometry import placement_meshes

MAX_TEXTURE_BYTES = 256 * 1024 * 1024
NON_MESH_MARKERS = {'SOUND', 'EFFECT', 'VOLUME', 'HELPER', 'TERRAIN'}

# Only formats whose operators exist in this Blender build are offered.
FORMATS = {
    'GLB': ('glTF Binary', '.glb', 'export_scene.gltf', {'export_format': 'GLB', 'use_selection': True, 'use_active_scene': True, 'export_animations': False}),
    'GLTF': ('glTF', '.gltf', 'export_scene.gltf', {'export_format': 'GLTF_SEPARATE', 'use_selection': True, 'use_active_scene': True, 'export_animations': False}),
    'FBX': ('FBX', '.fbx', 'export_scene.fbx', {'use_selection': True, 'bake_anim': False, 'path_mode': 'COPY', 'embed_textures': True}),
    'OBJ': ('Wavefront OBJ', '.obj', 'wm.obj_export', {'export_selected_objects': True, 'path_mode': 'COPY'}),
    'PLY': ('PLY', '.ply', 'wm.ply_export', {'export_selected_objects': True}),
    'STL': ('STL', '.stl', 'wm.stl_export', {'export_selected_objects': True}),
    'USD': ('Universal Scene Description', '.usd', 'wm.usd_export', {'selected_objects_only': True, 'export_textures_mode': 'NEW'}),
    'USDA': ('USD ASCII', '.usda', 'wm.usd_export', {'selected_objects_only': True, 'export_textures_mode': 'NEW'}),
    'USDC': ('USD Binary', '.usdc', 'wm.usd_export', {'selected_objects_only': True, 'export_textures_mode': 'NEW'}),
    'ABC': ('Alembic', '.abc', 'wm.alembic_export', {'selected': True, 'start': 1, 'end': 1, 'as_background_job': False}),
    'BLEND': ('Blender Scene', '.blend', None, {}),
}


def operator(name):
    group, name = name.split('.')
    return getattr(getattr(bpy.ops, group), name)


def available_formats():
    result = []
    for key, (label, extension, name, _kwargs) in FORMATS.items():
        try:
            if name:operator(name).get_rna_type()
        except (AttributeError, RuntimeError):continue
        result.append((key, label + ' (' + extension + ')', label))
    return result


@contextmanager
def realized_scene(roots, local_dependencies=False, pack_images=False):
    from .protection import model_error
    from .scene import matrix_has_shear
    roots = list(roots)
    if not roots:raise ValueError('Select Rust prefab placements to export')
    sources, unique, vertices = [], set(), 0
    transforms, checked = {}, {}
    for root in roots:
        problem = model_error(root, checked)
        if problem:raise ValueError(root.name + ': ' + problem)
        collection = root.instance_collection
        if not collection and root.get('ruster_marker') in NON_MESH_MARKERS:continue
        if not collection:raise ValueError(root.name + ': load its original Rust model before model export')
        for obj,matrix in placement_meshes(root,transforms):
            # Flattened objects cannot store shear in location/rotation/scale.
            # Bake the full affine matrix into an isolated copy when necessary.
            # Count those copies against the existing mesh allocation budget.
            baked=matrix_has_shear(matrix)
            key=(obj.data.as_pointer(),tuple(v for row in matrix for v in row) if baked else None)
            sources.append((obj,matrix,key,baked))
            if key not in unique:
                unique.add(key);vertices += len(obj.data.vertices)
    if not sources:raise ValueError('Selected prefabs have no readable mesh geometry')
    if len(sources) > 50000 or vertices > 2000000:
        raise ValueError('Export exceeds the bounded model budget; export a smaller selection')
    temporary = bpy.data.scenes.new('Rustmatics Model Export')
    meshes = {}
    materials, images, image_refs = {}, {}, {}
    texture_directory = tempfile.TemporaryDirectory(prefix='ruster-export-textures-')
    image_bytes = 0
    def local_image(image):
        nonlocal image_bytes
        pointer = image.as_pointer()
        if pointer in image_refs:return image_refs[pointer]
        packed = image.packed_file
        if not packed:raise ValueError('Original model texture is not packed')
        # A .blend can copy packed bytes directly without decoding the image.
        # Independent linked prefabs often contain the same texture. Preserve
        # distinct color/alpha interpretations even when the bytes match.
        if packed.size > MAX_TEXTURE_BYTES:
            raise ValueError('Textures exceed the bounded library copy budget; export a smaller selection')
        if pack_images:
            digest = hashlib.sha256(packed.data).hexdigest()
            key = (digest, image.colorspace_settings.name, image.alpha_mode)
        else:
            key = pointer
        if key not in images:
            image_bytes += packed.size if pack_images else image.size[0]*image.size[1]*16
            if image_bytes > MAX_TEXTURE_BYTES:
                raise ValueError('Textures exceed the bounded library copy budget; export a smaller selection')
            suffix = Path(image.filepath).suffix or '.png'
            if pack_images:
                result = images[key] = image.copy()
                result.filepath_raw = '//textures/' + digest + suffix
                for item in result.packed_files:item.filepath = result.filepath_raw
            else:
                # OBJ and FBX resolve actual files even for packed inputs.
                texture = Path(texture_directory.name)/(str(pointer)+suffix)
                texture.write_bytes(packed.data)
                result = images[key] = bpy.data.images.load(str(texture),check_existing=False)
                result.colorspace_settings.name = image.colorspace_settings.name
        image_refs[pointer] = images[key]
        return images[key]

    def local_material(material):
        if not material or not local_dependencies:return material
        key=material.as_pointer()
        if key not in materials:
            result=materials[key]=material.copy()
            if result.use_nodes:
                for node in result.node_tree.nodes:
                    if node.type!='TEX_IMAGE' or not node.image:continue
                    node.image=local_image(node.image)
        return materials[key]
    window = bpy.context.window
    original_scene = window.scene if window else None
    try:
        for obj, matrix, key, baked in sources:
            if key not in meshes:
                meshes[key] = obj.data.copy()
                if baked:
                    meshes[key].transform(matrix)
                    if matrix.determinant()<0:meshes[key].flip_normals()
                    meshes[key].update()
                if local_dependencies:
                    for index, material in enumerate(meshes[key].materials):
                        meshes[key].materials[index]=local_material(material)
            copy = bpy.data.objects.new(obj.name, meshes[key])
            temporary.collection.objects.link(copy)
            copy.matrix_world = Matrix.Identity(4) if baked else matrix
            # Source assets can use per-object material overrides.
            for index, slot in enumerate(obj.material_slots):
                if index < len(copy.material_slots):
                    copy.material_slots[index].link = 'OBJECT'
                    copy.material_slots[index].material = local_material(slot.material)
        if window:window.scene = temporary
        with bpy.context.temp_override(scene=temporary, view_layer=temporary.view_layers[0]):
            temporary.view_layers[0].update()
            for obj in temporary.objects:obj.select_set(True)
            temporary.view_layers[0].objects.active = next(iter(temporary.objects))
            yield temporary
    finally:
        if window:window.scene = original_scene
        # Unlink in batches: removing thousands of objects individually rescans
        # the entire document for users on every call.
        bpy.data.batch_remove(ids=[temporary, *temporary.objects])
        for copies in (meshes, materials, images):
            unused = [data for data in copies.values() if data.users == 0]
            if unused:bpy.data.batch_remove(ids=unused)
        texture_directory.cleanup()


def write_blend_scene(path, temporary):
    """Save only the realized scene, with standard Blender workspaces and no cache links."""
    # Saving this editor's mainfile would include protected originals and other
    # scenes. Write the isolated scene, then let a factory Blender process turn
    # that library into a regular mainfile without touching the user's session.
    with tempfile.TemporaryDirectory(prefix='.ruster-blend-', dir=path.parent) as directory:
        staged = Path(directory)/path.name
        bpy.data.libraries.write(str(staged), {temporary}, fake_user=True, compress=True)
        worker = Path(__file__).with_name('blend_export_worker.py')
        completed = subprocess.run([bpy.app.binary_path, '-b', '-t', '2', '--factory-startup',
            '--disable-autoexec', str(staged), '--python-exit-code', '1', '--python', str(worker)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=180)
        if completed.returncode or not staged.is_file() or not staged.stat().st_size:
            raise ValueError('Blender scene export failed: '+completed.stdout[-2000:])
        staged.replace(path)


def export_models(path, format_, roots):
    if format_ not in {item[0] for item in available_formats()}:
        raise ValueError('That exporter is unavailable in this Blender build')
    _label, extension, name, kwargs = FORMATS[format_]
    path = Path(path).with_suffix(extension)
    path.parent.mkdir(parents=True, exist_ok=True)
    with realized_scene(roots, local_dependencies=format_ in {'BLEND','FBX','OBJ','USD','USDA','USDC'},
                        pack_images=format_=='BLEND') as temporary:
        if name:
            result = operator(name)(filepath=str(path), **kwargs)
            if result != {'FINISHED'}:raise ValueError('Model exporter did not finish')
        else:
            write_blend_scene(path, temporary)
    if not path.is_file() or not path.stat().st_size:raise ValueError('Exporter did not produce a model file')
    return path
