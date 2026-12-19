from zmq.sugar.frame import Frame
from volttron.utils.frame_serialization import deserialize_frames, serialize_frames


def test_can_deserialize_homogeneous_string():
    abc = ["alpha", "beta", "gamma"]
    frames = [Frame(x.encode('utf-8')) for x in abc]

    deserialized = deserialize_frames(frames)

    for r in range(len(abc)):
        assert abc[r] == deserialized[r], f"Element {r} is not the same."


def test_can_serialize_homogeneous_strings():
    original = ["alpha", "beta", "gamma"]
    frames = serialize_frames(original)

    for r in range(len(original)):
        assert original[r] == frames[r].bytes.decode('utf-8'), f"Element {r} is not the same."


def test_mixed_array():
    original = ["alpha", dict(alpha=5, gamma="5.0", theta=5.0), "gamma", ["from", "to", 'VIP1',
                                                                          ['third', 'level',
                                                                           'here', 50]]]
    frames = serialize_frames(original)
    for x in frames:
        assert isinstance(x, Frame)

    after_deserialize = deserialize_frames(frames)

    for r in range(len(original)):
        assert original[r] == after_deserialize[r], f"Element {r} is not the same."


import json
import pytest


@pytest.mark.parametrize('message_id', [
    '1234567890123456789.123456789',
    '18446744073709551614.9223372036854775807',
    '0', '123', '1e20', 'true', 'false', 'null',
    '"quoted-id"', '{"id": 1}', '["id"]',
    '1797710000.000000.123456789.000000',
])
def test_router_preserves_opaque_identifiers_and_reply_bytes(message_id):
    header = ['123', '', 'VIP1', 'null', message_id]
    payload = {'bus': '', 'headers': {'TimeStamp': '2026-12-19T20:00:00Z'},
               'message': [{'temperature': 12.5}, {}]}
    wire = [Frame(value.encode('ascii')) for value in header]
    wire += [Frame(b'pubsub'), Frame(b'publish'), Frame(b'devices/test/site/device/all'),
             Frame(json.dumps(payload).encode('ascii'))]
    decoded = deserialize_frames(wire, preserve_strings=5)
    assert decoded[:5] == header
    assert decoded[-1] == payload
    reply = serialize_frames(decoded[:5] + ['pubsub', 'request_response', 1])
    assert reply[4].bytes == message_id.encode('ascii')


@pytest.mark.parametrize('message_id', ['1234567890123456789.123456789', 'null', '{"id": 1}'])
def test_agent_preserves_envelope_and_decodes_nested_payload(message_id):
    header = ['123', 'false', message_id, 'pubsub']
    wire = [Frame(value.encode('ascii')) for value in header]
    wire += [[Frame(b'request_response'), Frame(b'42')]]
    decoded = deserialize_frames(wire, preserve_strings=4)
    assert decoded[:4] == header
    assert decoded[4] == ['request_response', 42]


@pytest.mark.parametrize(('payload', 'expected'), [
    ('42', 42), ('12.5', 12.5), ('true', True), ('false', False),
    ('null', None), ('{"number": 3}', {'number': 3}), ('[1,2]', [1, 2]),
])
def test_payload_json_compatibility_is_unchanged(payload, expected):
    decoded = deserialize_frames([Frame(b'123'), Frame(payload.encode('ascii'))],
                                 preserve_strings=1)
    assert decoded[0] == '123'
    assert decoded[1] == expected
    assert type(decoded[1]) is type(expected)


def test_envelope_prefix_must_be_nonnegative():
    with pytest.raises(ValueError):
        deserialize_frames([], preserve_strings=-1)
