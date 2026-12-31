import io
import json

import pytest

from ruster.vendor.blender_mcp_client import BlenderConnection
from ruster.vendor.json_frame import ObjectFrame


def test_frame_all_split_points_with_escaping_and_utf8():
    msg = {'a': ['🧱', '\\', '}"{', '\\\\"}'], 'b': {'key': {}}}
    encoded = b' \n' + json.dumps(msg, ensure_ascii=False).encode()
    for split in range(1, len(encoded)):
        frame = ObjectFrame(len(encoded), 'limit')
        assert not frame.feed(encoded[:split])
        assert frame.feed(encoded[split:])
        assert json.loads(frame.data) == msg
    frame = ObjectFrame(len(encoded), 'limit')
    for pos, byte in enumerate(encoded):
        assert frame.feed(bytes([byte])) == (pos == len(encoded) - 1)


def test_frame_rejects_non_object_and_stops_before_overflow():
    with pytest.raises(ValueError, match='objects'):
        ObjectFrame(32, 'limit').feed(b'  []')
    frame = ObjectFrame(10, 'limit')
    assert not frame.feed(b'{"a":')
    with pytest.raises(ValueError, match='limit'):
        frame.feed(b'12345}')
    assert frame.data == b'{"a":'


class Reply(io.BytesIO):
    def recv(self, size):
        return self.read(min(137, size))

    def settimeout(self, value):
        pass

    def sendall(self, data):
        pass


def test_client_decodes_fragmented_image_once(monkeypatch):
    result = {'png': 'a' * 500000}
    sock = Reply(json.dumps({'status': 'success', 'result': result}).encode())
    connection = BlenderConnection('', 0, sock=sock)
    loads = json.loads
    calls = []
    def counted(data):
        calls.append(len(data))
        return loads(data)
    monkeypatch.setattr(json, 'loads', counted)
    assert connection.send_command('get_viewport_image') == result
    assert calls == [len(sock.getvalue())]


@pytest.mark.parametrize('bad', [b'{"result":', b'{"result": malformed}', b'{}{}'])
def test_client_drops_invalid_or_truncated_stream(bad):
    sock = Reply(bad)
    connection = BlenderConnection('', 0, sock=sock)
    with pytest.raises(Exception, match='Connection|Invalid'):
        connection.send_command('ping')
    assert sock.closed and connection.sock is None
