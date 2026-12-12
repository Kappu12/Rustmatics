import json

from ruster.assets import worker


def test_extract_reuses_workers_and_preserves_aggregate_progress(tmp_path, monkeypatch):
    seen = []

    def run_child(action, install, cache, *, group, offset, total, report):
        assert action == 'extract-group'
        ids = json.loads(group)
        assert 1 <= len(ids) <= worker.EXTRACTION_GROUP_SIZE
        assert offset == sum(map(len, seen)) and total == 19
        seen.append(ids)
        report.write_text(json.dumps({'done': len(ids), 'failures': []}))

    monkeypatch.setattr(worker, 'run_child', run_child)
    worker.extract('game', tmp_path, [*range(19), 1, 0])
    assert [uid for batch in seen for uid in batch] == list(range(19))
    assert len(seen) == 3
    status = json.loads((tmp_path / 'progress.json').read_text())
    assert status['extracted'] == status['current'] == status['total'] == 19


def test_extract_isolates_failed_child_and_keeps_model_warnings(tmp_path, monkeypatch):
    completed = []

    def run_child(action, install, cache, *, group, offset, total, report):
        ids = json.loads(group)
        assert offset == ids[0] and total == 10
        if 3 in ids:
            raise RuntimeError('worker timeout')
        completed.extend(ids)
        warnings = [{'uid': 5, 'error': 'texture warning'}] if 5 in ids else []
        report.write_text(json.dumps({'done': len(ids), 'failures': warnings}))

    monkeypatch.setattr(worker, 'run_child', run_child)
    worker.extract('game', tmp_path, list(range(10)))
    assert completed == [uid for uid in range(10) if uid != 3]
    assert json.loads((tmp_path / 'asset-report.json').read_text()) == [
        {'uid': 3, 'error': 'worker timeout'}, {'uid': 5, 'error': 'texture warning'}]
    assert json.loads((tmp_path / 'progress.json').read_text())['extracted'] == 9
