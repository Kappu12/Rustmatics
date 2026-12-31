import json
from contextlib import closing
from types import SimpleNamespace
import pytest

from ruster.assets import catalog, worker


@pytest.fixture
def install(tmp_path):
    root = tmp_path/'game'
    (root/'Bundles').mkdir(parents=True)
    (root/'RustClient.exe').touch()
    (root/'Bundles/props.bundle').write_bytes(b'UnityFS\0')
    return root


def test_extract_reuses_workers_and_preserves_aggregate_progress(tmp_path, monkeypatch, install):
    seen = []
    scans = []
    original = worker.bundle_inventory
    expected = original(install)
    monkeypatch.setattr(worker, 'bundle_inventory', lambda root: scans.append(root) or original(root))

    def run_child(action, install, cache, *, group, offset, total, report, inventory):
        assert action == 'extract-group'
        assert worker.read_inventory(inventory) == expected
        ids = json.loads(group)
        assert 1 <= len(ids) <= worker.EXTRACTION_GROUP_SIZE
        assert offset == sum(map(len, seen)) and total == 19
        seen.append(ids)
        report.write_text(json.dumps({'done': len(ids), 'failures': []}))

    monkeypatch.setattr(worker, 'run_child', run_child)
    worker.extract(install, tmp_path, [*range(19), 1, 0])
    assert scans == [install.resolve()]
    assert [uid for batch in seen for uid in batch] == list(range(19))
    assert len(seen) == 3
    status = json.loads((tmp_path / 'progress.json').read_text())
    assert status['extracted'] == status['current'] == status['total'] == 19


def test_extract_isolates_failed_child_and_keeps_model_warnings(tmp_path, monkeypatch, install):
    completed = []

    def run_child(action, install, cache, *, group, offset, total, report, inventory):
        ids = json.loads(group)
        assert offset == ids[0] and total == 10
        if 3 in ids:
            raise RuntimeError('worker timeout')
        completed.extend(ids)
        warnings = [{'uid': 5, 'error': 'texture warning'}] if 5 in ids else []
        report.write_text(json.dumps({'done': len(ids), 'failures': warnings}))

    monkeypatch.setattr(worker, 'run_child', run_child)
    worker.extract(install, tmp_path, list(range(10)))
    assert completed == [uid for uid in range(10) if uid != 3]
    assert json.loads((tmp_path / 'asset-report.json').read_text()) == [
        {'uid': 3, 'error': 'worker timeout'}, {'uid': 5, 'error': 'texture warning'}]
    assert json.loads((tmp_path / 'progress.json').read_text())['extracted'] == 9


def test_extraction_skips_warm_models_and_invalidates_changed_dependencies(tmp_path, monkeypatch, install):
    inventory = worker.bundle_inventory(install)
    revision = worker.catalog_revision(tmp_path, inventory)
    folder = tmp_path/'prefabs'
    folder.mkdir()
    with closing(catalog.connect(tmp_path)) as db, db:
        for uid, path in enumerate(['assets/props/item.prefab','assets/light_fixtures/lamp.prefab']):
            db.execute('INSERT INTO names VALUES(?,?)',(uid,path))
            db.execute('INSERT INTO assets VALUES(?,?,?,?)',(path,'Bundles/props.bundle','@scene:Props',0))
            signature = worker.model_revision(install/'Bundles/props.bundle', path, revision)
            (folder/f'{uid}.stamp').write_text(signature)
            (folder/f'{uid}.json.gz').write_bytes(b'cached')

    calls = []
    def run_child(action, install, cache, *, group, offset, total, report, inventory):
        ids = json.loads(group)
        calls.append((ids,offset,total))
        report.write_text(json.dumps({'done': len(ids), 'failures': []}))

    monkeypatch.setattr(worker,'run_child',run_child)
    worker.extract(install,tmp_path,[0,1,1])
    assert not calls
    assert json.loads((tmp_path/'progress.json').read_text())['extracted']==2
    (folder/'1.stamp').write_text('stale')
    worker.extract(install,tmp_path,[0,1])
    assert calls==[([1],1,2)]
    (install/'Bundles/materials.bundle').write_bytes(b'UnityFS\0')
    worker.extract(install,tmp_path,[0,1])
    assert calls[-1]==([0,1],0,2)


def test_inventory_rejects_bundle_paths_outside_install(tmp_path):
    snapshot=tmp_path/'bundles.json'
    snapshot.write_text(json.dumps([['../outside.bundle',0,0]]))
    with pytest.raises(ValueError,match='Invalid path'):
        worker.read_inventory(snapshot)


def test_extract_cli_accepts_bounded_id_list_without_session_files(monkeypatch, tmp_path, install):
    import sys
    from ruster.core import process_limits
    monkeypatch.setattr(process_limits,'protect_process',lambda *_:None)
    calls=[]
    monkeypatch.setattr(worker,'extract',lambda root,cache,ids:calls.append(ids))
    ids=[*range(1,100),4294967295]
    monkeypatch.setattr(sys,'argv',['worker.py','extract','--install',str(install),
                                  '--cache',str(tmp_path),'--group',json.dumps(ids)])
    monkeypatch.setenv('OPENBLAS_NUM_THREADS','1')
    monkeypatch.setenv('OMP_NUM_THREADS','1')
    assert worker.main()==0 and calls==[ids]


def test_scene_scan_resumes_and_remembers_earlier_prefab_ids(tmp_path, install, monkeypatch):
    seen = []
    def candidate(uid):
        return SimpleNamespace(path_id=uid, type=SimpleNamespace(name='GameObject'),
            peek_name=lambda: seen.append(uid) or f'Assets/props/{uid}.prefab')
    objects = {uid:candidate(uid) for uid in range(1,11)}

    class Environment:
        def __init__(self,path):pass
        def get_cab(self,name):
            assert name=='BuildPlayer-Props'
            return SimpleNamespace(objects=objects)

    # First request scans past a future target. The last request continues
    # from that point, leaving the trailing two GameObjects untouched.
    with closing(catalog.connect(tmp_path)) as db,db:
        for uid, target in enumerate([6,3,8],1):
            path = f'assets/props/{target}.prefab'
            db.execute('INSERT INTO names VALUES(?,?)',(uid,path))
            db.execute('INSERT INTO assets VALUES(?,?,?,?)',(path,'Bundles/props.bundle','@scene:Props',0))
    exported = []
    monkeypatch.setattr(worker,'export_prefab',lambda env,reader,*args: exported.append(reader.path_id))
    result = worker.extract_batch(SimpleNamespace(Environment=Environment),install,tmp_path,[1,2,3])
    assert result=={'done':3,'failures':[]}
    assert exported==[6,3,8] and seen==list(range(1,9))
    assert catalog.find(tmp_path,2)[2:]==('BuildPlayer-Props',3)
