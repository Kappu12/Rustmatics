"""Prepare a requested preview and reuse the process for nearby queued models."""
import argparse
import gzip
import json
from pathlib import Path
import sys
import traceback
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--cache',required=True,type=Path)
    parser.add_argument('--uid',required=True,type=int)
    parser.add_argument('--upcoming',nargs='*',type=int,default=[])
    parser.add_argument('--report',required=True,type=Path)
    parser.add_argument('--parent-pid',type=int)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    from ruster.core.project import atomic_write
    try:
        from ruster.core.process_limits import protect_process,MIB
        protect_process(2048*MIB,args.parent_pid)
        import bpy
        from ruster import scene
        from ruster.core import wire
        scene.cache_dir=lambda:args.cache
        bpy.ops.wm.read_factory_settings(use_empty=True)
        obj=scene.root_object([wire.encode(2,0,args.uid)],bpy.context.scene.collection)
        if not scene.attach_visual(obj) or not obj.get('ruster_visual'):
            raise ValueError(obj.get('ruster_model_error','The cached asset has no model to prepare'))
        result={'asset_key':scene.model_asset_key(args.uid)}
    except Exception as error:
        traceback.print_exc()
        result={'error':str(error)}
    atomic_write(args.report,json.dumps(result).encode())
    if result.get('error'):raise RuntimeError(result['error'])
    # The requested library is already verified and published. Each extra is
    # optional: a failed one gets the normal individual retry on its own turn.
    from ruster.protection import library_path
    deadline=time.monotonic()+1.
    for uid in args.upcoming[:7]:
        if time.monotonic()>=deadline:break
        try:
            path=args.cache/'prefabs'/f'{uid}.json.gz'
            if not path.is_file() or library_path(scene.model_asset_key(uid)).is_file():continue
            with gzip.open(path,'rt',encoding='utf-8') as stream:metadata=json.load(stream)
            if metadata.get('marker') or not metadata.get('meshes'):continue
            bpy.ops.wm.read_factory_settings(use_empty=True)
            obj=scene.root_object([wire.encode(2,0,uid)],bpy.context.scene.collection)
            scene.attach_visual(obj)
        except Exception:
            traceback.print_exc()


if __name__=='__main__':main()
