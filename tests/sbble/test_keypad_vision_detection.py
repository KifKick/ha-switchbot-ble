"""Offline-only checks for standard Vision detection transactions."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from custom_components.ha_switchbot_ble.sbble.devices.keypads.keypad_vision_detection import (
    OPTIONS,
    REGISTERS,
    DetectionAttempt,
    change_detection,
    detection_command,
)

READS = ["570F530108", "570F53010A", "570F53010B"]
BASELINE = [bytes((1, 3)), bytes((1, 1)), bytes((1, 15))]


@pytest.mark.parametrize("field,option,code", [
    (field, option, code) for field, options in OPTIONS.items()
    for option, code in options.items()
])
def test_command_allowlist(field, option, code):
    assert detection_command(field, option) == f"570F5201{REGISTERS[field]}{code:02X}"


@pytest.mark.parametrize("field,option", [
    ("detection_trigger", "schedule"), ("deactivation_interval", "10"),
    ("deactivation_interval", "1"), ("deactivation_interval", "05"),
    ("deactivation_interval", 0), ("deactivation_interval", True),
    ("detection_sensitivity", "HIGH"), ("unknown", "low"),
    ("detection_trigger", []),
])
def test_bad_input_no_contact(field, option):
    request = AsyncMock()
    with pytest.raises(ValueError):
        asyncio.run(change_detection(request, field, option))
    request.assert_not_awaited()


@pytest.mark.parametrize("field,option,code", [
    ("detection_sensitivity", "medium", 2),
    ("detection_sensitivity", "low", 1),
    ("detection_trigger", "manual", 2),
    ("deactivation_interval", "0", 0),
    ("deactivation_interval", "5", 5),
    ("deactivation_interval", "30", 30),
    ("deactivation_interval", "60", 60),
])
def test_success(field, option, code):
    after = list(BASELINE)
    after[list(REGISTERS).index(field)] = bytes((1, code))
    request = AsyncMock(side_effect=[*BASELINE, bytes((1,)), *after])
    result = asyncio.run(change_detection(request, field, option))
    assert result.status == "verified" and result.write_attempted
    assert result.after == result.before | {
        field: code if field == "deactivation_interval" else option,
    }
    assert [c.args[0] for c in request.await_args_list] == [
        *READS, detection_command(field, option), *READS,
    ]


def test_zero_pre_read_can_restore():
    request = AsyncMock(side_effect=[*BASELINE[:2], bytes((1, 0)), bytes((1,)), *BASELINE])
    result = asyncio.run(change_detection(request, "deactivation_interval", "15"))
    assert result.status == "verified" and result.before["deactivation_interval"] == 0


def test_no_change():
    request = AsyncMock(side_effect=BASELINE)
    result = asyncio.run(change_detection(request, "detection_trigger", "auto"))
    assert result.status == "unchanged" and not result.write_attempted
    assert request.await_count == 3


@pytest.mark.parametrize("field,option", [
    ("detection_sensitivity", "low"), ("detection_trigger", "auto"),
    ("deactivation_interval", "5"),
])
def test_schedule_protected(field, option):
    request = AsyncMock(side_effect=[BASELINE[0], bytes((1, 3)), BASELINE[2]])
    result = asyncio.run(change_detection(request, field, option))
    assert result.status == "schedule_active" and not result.write_attempted
    assert result.after == result.before
    assert request.await_count == 3


@pytest.mark.parametrize("phase,reply", [
    (0, b""), (0, bytes((9,))), (1, bytes((1, 0))),
    (2, bytes((1, 10))), (2, bytes((1, 61))),
])
def test_invalid_pre_read(phase, reply):
    responses = list(BASELINE)
    responses[phase] = reply
    request = AsyncMock(side_effect=responses)
    result = asyncio.run(change_detection(request, "detection_trigger", "manual"))
    assert result.status == "invalid_pre_read" and not result.write_attempted
    assert request.await_count == phase + 1


@pytest.mark.parametrize("ack", [b"", bytes((9,)), bytes((6,))])
def test_no_retry_on_ack(ack):
    request = AsyncMock(side_effect=[*BASELINE, ack])
    result = asyncio.run(change_detection(request, "detection_trigger", "manual"))
    assert result.status == "write_unconfirmed" and result.write_attempted
    assert request.await_count == 4


@pytest.mark.parametrize("after,status", [
    (BASELINE, "mismatch"),
    ([bytes((1, 2)), bytes((1, 2)), BASELINE[2]], "mismatch"),
    ([BASELINE[0], bytes((1, 2)), bytes((1, 0))], "mismatch"),
    ([BASELINE[0], bytes((1, 2)), bytes((1, 10))], "invalid_readback"),
])
def test_readback_checks_all_fields(after, status):
    request = AsyncMock(side_effect=[*BASELINE, bytes((1,)), *after])
    result = asyncio.run(change_detection(request, "detection_trigger", "manual"))
    assert result.status == status and result.write_attempted
    assert request.await_count == 7


@pytest.mark.parametrize("phase", range(7))
def test_timeout(phase):
    async def run():
        responses = [*BASELINE, bytes((1,)), BASELINE[0], bytes((1, 2)), BASELINE[2]]
        calls = []

        async def request(command):
            calls.append(command)
            if len(calls) == phase + 1:
                await asyncio.sleep(1)
            return responses[len(calls) - 1]

        result = await change_detection(request, "detection_trigger", "manual", timeout=0.01)
        assert result.status == "timeout" and result.write_attempted == (phase >= 3)
        assert len(calls) == phase + 1

    asyncio.run(run())


@pytest.mark.parametrize("phase", range(7))
@pytest.mark.parametrize("error,status", [(OSError, "transport_error"),
                                          (asyncio.CancelledError, "cancelled")])
def test_error_propagates(phase, error, status):
    replies = [*BASELINE, bytes((1,)), BASELINE[0], bytes((1, 2)), BASELINE[2]]
    replies[phase] = error()
    request = AsyncMock(side_effect=replies)
    attempt = DetectionAttempt()
    with pytest.raises(error):
        asyncio.run(change_detection(request, "detection_trigger", "manual", attempt=attempt))
    assert attempt.status == status and attempt.write_attempted == (phase >= 3)
    assert request.await_count == phase + 1


def test_stale_attempt_rejected():
    request = AsyncMock()
    with pytest.raises(ValueError):
        asyncio.run(change_detection(request, "detection_trigger", "manual",
                                     attempt=DetectionAttempt(status="verified")))
    request.assert_not_awaited()


@pytest.mark.parametrize("field,option,after", [
    ("detection_sensitivity", "medium", [bytes((1, 2)), BASELINE[1], BASELINE[2]]),
    ("detection_trigger", "manual", [BASELINE[0], bytes((1, 2)), BASELINE[2]]),
    ("deactivation_interval", "0", [BASELINE[0], BASELINE[1], bytes((1, 0))]),
])
def test_encrypted_live_path(field, option, after):
    from tests.sbble.test_transport import FakeClient, _connect
    from tests.sbble.test_vision_settings_transport import device_for

    async def run():
        device = device_for()
        device.data = {"vision_voice_volume": "mute", "vision_settings_status": "complete"}
        replies = iter([*BASELINE, bytes((1,)), *after])
        seen = []

        def respond(command):
            seen.append(command)
            return next(replies)

        client = FakeClient(respond, True)
        published = []
        device.subscribe(lambda: published.append((client.is_connected, dict(device.data))))
        with _connect([client]):
            await device.set_vision_detection(field, option)
        assert seen == [bytes.fromhex(s) for s in
                        [*READS, detection_command(field, option), *READS]]
        assert device.vision_detection_report["status"] == "verified"
        assert str(device.data[f"vision_{field}"]) == option
        assert device.data["vision_voice_volume"] == "mute"
        assert device.data["vision_settings_status"] == "complete"
        assert len(published) == 1 and not published[0][0]
        assert not device._vision_reading and not device._conn.lock.locked()

    asyncio.run(run())


@pytest.mark.parametrize("replies,status,expected", [
    ([bytes((9,))], "invalid_pre_read", (None, None, None)),
    ([*BASELINE, bytes((9,))], "write_unconfirmed", (None, None, None)),
    ([*BASELINE, bytes((1,)), bytes((1, 2)), bytes((1, 2)), BASELINE[2]],
     "mismatch", ("medium", "manual", 15)),
    ([*BASELINE, bytes((1,)), bytes((9,))], "invalid_readback", (None, None, None)),
])
def test_live_failure(replies, status, expected):
    from custom_components.ha_switchbot_ble.sbble import OperationError
    from tests.sbble.test_transport import FakeClient, _connect
    from tests.sbble.test_vision_settings_transport import device_for

    async def run():
        device = device_for()
        device.data = {"vision_voice_volume": "mute"}
        it = iter(replies)
        client = FakeClient(lambda _: next(it), True)
        with _connect([client]), pytest.raises(OperationError, match=status):
            await device.set_vision_detection("detection_trigger", "manual")
        assert device.vision_detection_report["status"] == status
        assert tuple(device.data[f"vision_{key}"] for key in OPTIONS) == expected
        assert device.data["vision_voice_volume"] == "mute"
        assert not client.is_connected and not device._vision_reading
        assert len(client.written) == len(replies) + 1

    asyncio.run(run())


def test_pro_rejected_before_connection():
    from custom_components.ha_switchbot_ble.sbble import Model, OperationError
    from tests.sbble.test_vision_settings_transport import device_for

    async def run():
        device = device_for(Model.KEYPAD_VISION_PRO)
        with pytest.raises(OperationError, match="not validated"):
            await device.set_vision_detection("detection_trigger", "manual")
        assert device.vision_detection_report is None

    asyncio.run(run())


def test_live_busy_and_shared_guard():
    from unittest.mock import patch

    from custom_components.ha_switchbot_ble.sbble import OperationError
    from custom_components.ha_switchbot_ble.sbble.core import connection as conn_mod
    from tests.sbble.test_vision_settings_transport import device_for

    async def run():
        device = device_for()
        device.data = {"vision_detection_trigger": "auto"}
        old = dict(device.data)
        establish = AsyncMock()
        with patch.object(conn_mod, "establish_connection", establish):
            async with device._conn.lock:
                with pytest.raises(OperationError, match="busy"):
                    await device.set_vision_detection("detection_trigger", "manual")
            device._vision_reading = True
            with pytest.raises(OperationError, match="already in progress"):
                await device.set_vision_detection("detection_trigger", "manual")
        establish.assert_not_awaited()
        assert device.data == old
        assert device.vision_detection_report["status"] == "busy"
        assert not device.vision_detection_report["write_attempted"]

    asyncio.run(run())


def test_cleanup_failure_not_verified():
    from custom_components.ha_switchbot_ble.sbble.core.connection import ReadCleanupError
    from tests.sbble.test_transport import FakeClient, _connect
    from tests.sbble.test_vision_settings_transport import device_for

    async def run():
        device = device_for()
        replies = iter([*BASELINE, bytes((1,)), BASELINE[0], bytes((1, 2)), BASELINE[2]])
        client = FakeClient(lambda _: next(replies), True)
        original_disconnect = client.disconnect
        client.disconnect = AsyncMock(side_effect=OSError("simulated failure"))
        with _connect([client]), pytest.raises(ReadCleanupError):
            await device.set_vision_detection("detection_trigger", "manual")
        assert device.vision_detection_report["status"] == "cleanup_failed"
        assert all(device.data[f"vision_{key}"] is None for key in OPTIONS)
        assert not device._vision_reading
        assert device._conn._read_cleanup_pending
        client.disconnect = original_disconnect
        await device.disconnect()
        assert not client.is_connected

    asyncio.run(run())
