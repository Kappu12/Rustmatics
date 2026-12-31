"""Versioned .ruster ZIP container. Never extracts arbitrary archive paths."""
from pathlib import Path
import hashlib
import json
import os
import tempfile
import zipfile
from .wire import FormatError

SCHEMA = 1
MAX_MEMBER = 1024 * 1024 * 1024
MAX_TOTAL = 2 * MAX_MEMBER
CHUNK_SIZE = 512 * 1024
COMPRESSED_BLEND_HEADERS = (b'\x28\xb5\x2f\xfd', b'\x1f\x8b')  # Zstandard, gzip


def atomic_write(path, data, *, overwrite=True):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=f'.{path.name}.', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temp, path)
        elif os.name == 'nt':
            os.rename(temp, path)  # Windows rename fails if the destination exists.
        else:
            os.link(temp, path)  # Publish a complete file without replacing a concurrent writer.
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _copy_member(source, target, *, scene=False):
    """Hash exactly the bytes written, keeping only a bounded chunk in memory."""
    digest = hashlib.sha256()
    size = 0
    header = b''
    while chunk := source.read(CHUNK_SIZE):
        if not size:
            header = chunk[:7]
        size += len(chunk)
        if size > MAX_MEMBER:
            raise FormatError('Project member exceeds the size limit')
        digest.update(chunk)
        target.write(chunk)
    if scene and not header.startswith((b'BLENDER', *COMPRESSED_BLEND_HEADERS)):
        raise FormatError('Invalid Blender scene')
    return digest.hexdigest()


def save(path, blend_path, mode, source_map=None, title='Untitled'):
    if mode not in ('BLENDER', 'MAP', 'PREFAB'):
        raise FormatError('Invalid project mode')
    files = {'scene.blend': Path(blend_path)}
    if source_map:
        files['source.map'] = Path(source_map)
    if mode == 'MAP' and 'source.map' not in files:
        raise FormatError('Map projects require their source map')
    from ruster import __version__
    manifest = {'format': 'ruster', 'schema': SCHEMA, 'app_version': __version__,
                'title': title, 'mode': mode, 'files': {}}
    for file in files.values():
        if file.stat().st_size > MAX_MEMBER:
            raise FormatError('Project member exceeds the size limit')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=f'.{path.name}.', dir=path.parent)
    os.close(fd)
    try:
        with zipfile.ZipFile(temp, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
            for name, file in files.items():
                with file.open('rb') as source:
                    # A ZipInfo defaults to STORED. Other members inherit the
                    # archive's compression, including older uncompressed scenes.
                    packed = name == 'scene.blend' and source.peek(4).startswith(COMPRESSED_BLEND_HEADERS)
                    with archive.open(zipfile.ZipInfo(name) if packed else name, 'w') as target:
                        manifest['files'][name] = _copy_member(source, target)
            archive.writestr('manifest.json', json.dumps(manifest, indent=2))
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def unpack(path, destination):
    """Stream to private staging files and verify every member before publication."""
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        allowed = {'manifest.json', 'scene.blend', 'source.map'}
        if len(names) != len(set(names)) or set(names) - allowed:
            raise FormatError('Unexpected or duplicate project members')
        if not {'manifest.json', 'scene.blend'} <= set(names):
            raise FormatError('Missing project manifest or scene')
        if any(i.file_size > MAX_MEMBER for i in archive.infolist()) or sum(i.file_size for i in archive.infolist()) > MAX_TOTAL:
            raise FormatError('Project exceeds the size limit')
        if archive.getinfo('manifest.json').file_size > 65536:
            raise FormatError('Manifest is too large')
        manifest = json.loads(archive.read('manifest.json'))
        if manifest.get('format') != 'ruster' or manifest.get('schema') != SCHEMA:
            raise FormatError('Unsupported .ruster project version')
        if manifest.get('mode') not in ('BLENDER', 'MAP', 'PREFAB'):
            raise FormatError('Invalid project mode')
        hashes = manifest.get('files', {})
        expected = set(names) - {'manifest.json'}
        if set(hashes) != expected or (manifest['mode'] == 'MAP' and 'source.map' not in expected):
            raise FormatError('Project file list does not match its manifest')
        destination = Path(destination)
        parent = destination if destination.is_dir() else destination.parent
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.ruster-open-', dir=parent) as staging:
            for name in sorted(expected):
                with archive.open(name) as source, (Path(staging) / name).open('wb') as target:
                    digest = _copy_member(source, target, scene=name == 'scene.blend')
                if digest != hashes[name]:
                    raise FormatError(f'Project integrity check failed: {name}')
            destination.mkdir(exist_ok=True)
            for name in expected:
                os.replace(Path(staging) / name, destination / name)
    return manifest
