"""Large repeated compositions yield between batches and remain cancelable."""
import os,sys,tempfile,traceback,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
if '--' in sys.argv:sys.path.insert(0,sys.argv[sys.argv.index('--')+1])
import bpy,ruster
from ruster import app,scene,studio,loading,quitting,construction
from ruster.core import wire
from ruster.core.rustedit_prefab import RustEditPrefab


def run():
    with tempfile.TemporaryDirectory() as directory:
        os.environ['RUSTER_USER_DIR']=directory
        ruster.register();studio.new_prefab()
        # Idle hosting sleeps until a command or maintenance deadline. A busy
        # client gets bounded dispatch, and pending work wakes the next pump.
        import queue
        from types import SimpleNamespace
        from ruster import headless
        from ruster.vendor.blender_mcp_bridge import BlenderMCPServer
        server = BlenderMCPServer()
        server.running = True
        updates = []
        real_bpy = headless.bpy
        headless.bpy = SimpleNamespace(context=SimpleNamespace(
            view_layer=SimpleNamespace(update=lambda: updates.append(1))))
        try:
            deadlines = {'preview': time.monotonic() + 10}
            assert headless.pump(server, deadlines) == .5 and not updates
            def execute(command):
                time.sleep(.01)
                return command
            server.execute_command = execute
            replies = [queue.Queue(1) for _ in range(2)]
            for index, reply in enumerate(replies):
                server.command_queue.put((index, reply))
            server.command_ready.set()
            headless.pump(server, deadlines)
            assert replies[0].get_nowait() == '0' and replies[1].empty()
            assert server.command_ready.is_set()
            headless.pump(server, deadlines)
            assert replies[1].get_nowait() == '1' and not server.command_ready.is_set()
            assert len(updates) == 2
        finally:
            headless.bpy = real_bpy
            server.stop()
        records=[[wire.encode(2,0,42)] for _ in range(2000)]
        path=Path(directory)/'large.prefab';path.write_bytes(RustEditPrefab.create(records).write())
        native_attach=scene.attach_visual;native_request=app.request_assets
        calls=[]
        scene.attach_visual=lambda obj,**kwargs:calls.append(obj['ruster_instance']) or True
        app.request_assets=lambda ids:True
        try:
            group=studio.import_prefab(path)
            assert len(group.children)==2000 and not calls,'Import synchronously attached previews'
            app._visual_queue=[42]
            started=time.perf_counter();delay=app.load_visuals()
            assert 0<len(calls)<=app.VISUALS_PER_TICK and delay is not None
            assert app._visual_queue==[42],'One UID must remain queued until every placement is attached'
            # Native names and deletion can change while the iterator yields.
            root=group.children[-1];root.name='Renamed while loading'
            bpy.data.objects.remove(group.children[-2],do_unlink=True)
            while app._visual_queue:app.load_visuals()
            assert len(set(calls))==1999 and len(calls)==1999
            elapsed=time.perf_counter()-started
            app._visual_queue=[42];calls.clear();app.load_visuals()
            bpy.ops.ruster.cancel_assets();app.load_visuals()
            assert not app._visual_queue and app._visual_iterator is None
            assert not app._visual_groups and app._visual_model is None
            # Distinct model types should not each walk the entire imported map.
            roots=scene.prefab_roots()
            from ruster import preview_jobs
            prepare=preview_jobs.prepare
            preview_jobs.prepare=lambda *_:('ERROR','Bad preview')
            try:
                app.queue_visuals([42])
                assert app.load_visuals() is not None
                assert 0<sum(o.get('ruster_model_error')=='Bad preview' for o in roots)<=app.VISUALS_PER_TICK
                while app._visual_queue:app.load_visuals()
                assert all(o.get('ruster_model_error')=='Bad preview' for o in roots)
                assert app._visual_error is None and not bpy.context.scene.ruster.busy
            finally:preview_jobs.prepare=prepare
            for i,obj in enumerate(roots):obj['ruster_uid']=str(100+i%100)
            native_roots=scene.prefab_roots
            scans=[]
            def counted_roots():
                scans.append(1)
                return native_roots()
            scene.prefab_roots=counted_roots
            try:
                calls.clear();app._visual_queue=list(range(100,200))
                while app._visual_queue:app.load_visuals()
                assert len(calls)==len(set(calls))==1999
                assert len(scans)==2,scans  # One index and one final summary.
                assert not app._visual_groups
            finally:scene.prefab_roots=native_roots
            print(f'RUSTER_BATCH_INDEX_OK: 100 types, {len(scans)} scans',flush=True)
            print(f'RUSTER_LOADING_BUDGET_OK: 1999 placements in {elapsed:.3f}s; maximum {app.VISUALS_PER_TICK} per tick',flush=True)
        finally:scene.attach_visual=native_attach;app.request_assets=native_request
        native_summary=loading.model_summary;counts=[]
        loading._summary_cache=None
        loading.model_summary=lambda:counts.append(1) or dict(READY=1999)
        try:
            for _ in range(20):loading.cached_model_summary()
            assert len(counts)==1,'Every viewport redraw rescanned the scene'
        finally:loading.model_summary=native_summary
        native_groups=construction.symmetry_groups;scans=[]
        def groups(*args,**kwargs):
            scans.append(1);return native_groups(*args,**kwargs)
        construction.symmetry_groups=groups
        try:
            bpy.context.scene.ruster_construction.symmetry=False
            scans.clear()
            for _ in range(20):construction.sync_symmetry(bpy.context.scene)
            assert not scans,'Disabled symmetry scanned the scene on dependency updates'
        finally:construction.symmetry_groups=native_groups
        native_bpy=app.bpy
        app.bpy=SimpleNamespace(context=SimpleNamespace(window_manager=SimpleNamespace(is_interface_locked=True)))
        queued=app._visual_queue[:]
        try:
            assert app.load_visuals()==.1 and app.poll_job()==.5
            assert app._visual_queue==queued,'Asset timers mutated a locked scene'
        finally:app.bpy=native_bpy
        native_start=app.start_job;starts=[]
        app._job=SimpleNamespace(poll=lambda:0,returncode=0)
        app._job_action='extract';app._job_ids={42};app._job_cancelled=False
        try:
            bpy.ops.ruster.cancel_assets()
            assert app.request_assets([42])
            assert app._pending_asset_ids=={42},'Retry was mistaken for canceled in-flight work'
            app.start_job=lambda action,ids:starts.append((action,ids))
            assert app.poll_job()==.5
            assert starts==[('extract',[42])],'Completion discarded a request made after Cancel'
        finally:
            app.start_job=native_start;app._job=None;app._job_action=None
            app._job_ids.clear();app._pending_asset_ids.clear();app._job_cancelled=False
        # Save-status polling must yield on the same large scene too. Closing
        # still compares the complete document, including during a partial scan.
        app.save_project(Path(directory)/'large.ruster')
        samples=[]
        def refresh_status():
            for _ in range(10000):
                started=time.perf_counter();delay=quitting.status_tick()
                samples.append(time.perf_counter()-started)
                if delay==1.:return
                assert delay==.01
            raise AssertionError('Save-status scan never completed')
        assert quitting.status_tick()==.01 and quitting._status_scan is not None
        root=scene.prefab_roots()[0];saved_location=root.location.copy()
        root.location.x+=5
        assert quitting.has_unsaved_changes(),'A partial status scan hid unsaved work at close'
        refresh_status();refresh_status()
        assert quitting.save_status()=='Unsaved changes'
        root.location=saved_location
        refresh_status()
        assert quitting.save_status()=='Saved','Returning to the saved document stayed dirty'
        assert quitting.status_tick()==.01
        quitting.mark_saved()
        assert quitting._status_scan is None,'Save retained a scan from the previous savepoint'
        assert quitting.status_tick()==.01
        quitting.reset()
        assert quitting._status_scan is None,'New retained references to the previous scene'
        assert len(samples)>len(scene.prefab_roots())//quitting.STATUS_STEPS_PER_TICK
        print(f'RUSTER_STATUS_BUDGET_OK: {len(samples)} ticks; maximum {max(samples)*1000:.2f}ms',flush=True)
        # A map with >100 uncached types should progress without manual model
        # selection, prioritizing common pieces and ignoring deleted roots.
        studio.new_prefab()
        objects=[scene.root_object([wire.encode(2,0,i)],bpy.context.scene.collection)
                 for i in [*range(1,111),109,109]]
        batches=[]
        def fake_start(action,ids):
            assert action=='extract'
            batches.append(list(ids))
            app._job_action=action;app._job_ids=set(ids);app._job_cancelled=False
            app._job=SimpleNamespace(poll=lambda:0,returncode=0)
            bpy.context.scene.ruster.busy=True
        def fake_link(obj,**kwargs):
            obj['ruster_visual']=True
            return True
        app.start_job=fake_start;scene.attach_visual=fake_link
        try:
            app.request_missing_visuals(objects,batch_import=True)
            assert len(batches)==1 and 109 in batches[0]
            assert loading.model_summary()['LOADING']==len(objects)
            bpy.data.objects.remove(objects[109],do_unlink=True)
            while app._job or app._visual_queue:
                if app._job:app.poll_job()
                else:app.load_visuals()
                assert len(batches)<20
            assert all(len(batch)<=app.IMPORT_BATCH_SIZE for batch in batches)
            assert sorted(uid for batch in batches for uid in batch)==list(range(1,110))
            assert not app._import_ids and not bpy.context.scene.ruster.busy
            assert loading.model_summary()['READY']==111
            for root in scene.prefab_roots():root['ruster_visual']=False
            app.request_missing_visuals(scene.prefab_roots(),batch_import=True)
            assert app._import_ids
            bpy.ops.ruster.cancel_assets()
            app.poll_job()
            assert not app._import_ids and not app._job and not app._visual_queue
            assert loading.model_summary()['MISSING']==111
            print('RUSTER_IMPORT_BATCHES_OK',flush=True)
        finally:
            app.start_job=native_start;scene.attach_visual=native_attach
        ruster.unregister()


try:run()
except Exception:traceback.print_exc();os._exit(1)
