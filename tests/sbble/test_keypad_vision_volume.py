"""Offline-only checks for targeted Vision volume operations."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.ha_switchbot_ble.sbble.devices.keypads.keypad_vision_volume import (
    CHANNELS,
    VOLUME_LEVELS,
    VOLUME_READ,
    VolumeAttempt,
    change_volume,
    volume_command,
)


@pytest.mark.parametrize("channel,selector", CHANNELS.items())
@pytest.mark.parametrize("value,code", tuple(zip(VOLUME_LEVELS, range(1, 5), strict=True)))
def test_volume_command(channel, selector, value, code):
    assert volume_command(channel, value) == f"570F52010C{code:02X}{selector:02X}"


@pytest.mark.parametrize("channel,value", [("both", "low"), ("voice_volume", "invalid"),
                                         ("signal_tone_volume", 0)])
def test_invalid_input_never_contacts_device(channel, value):
    request = AsyncMock()
    with pytest.raises(ValueError):
        asyncio.run(change_volume(request, channel, value))
    request.assert_not_awaited()


@pytest.mark.parametrize("channel,value,cmd,after", [
    ("voice_volume", "low", "570F52010C0202", b"\x01\x02\x03"),
    ("signal_tone_volume", "high", "570F52010C0401", b"\x01\x01\x04"),
])
def test_success_preserves_other_channel(channel, value, cmd, after):
    request = AsyncMock(side_effect=[b"\x01\x01\x03", b"\x01", after])
    r = asyncio.run(change_volume(request, channel, value))
    assert r.status == "verified"
    assert r.write_attempted
    assert r.after == r.before | {channel: value}
    assert [c.args[0] for c in request.await_args_list] == [VOLUME_READ, cmd, VOLUME_READ]


def test_no_change_no_write():
    request = AsyncMock(return_value=b"\x01\x01\x03")
    r = asyncio.run(change_volume(request, "voice_volume", "mute"))
    assert r.status == "unchanged" and not r.write_attempted
    request.assert_awaited_once_with(VOLUME_READ)


@pytest.mark.parametrize("reply", [b"", b"\x09", b"\x06\x01\x03", b"\x01\x01",
                                  b"\x01\x00\x03", b"\x01\x01\x05"])
def test_invalid_pre_read_no_write(reply):
    request = AsyncMock(return_value=reply)
    r = asyncio.run(change_volume(request, "voice_volume", "low"))
    assert r.status == "invalid_pre_read" and not r.write_attempted
    request.assert_awaited_once_with(VOLUME_READ)


@pytest.mark.parametrize("reply", [b"", b"\x09", b"\x06", b"\x02"])
def test_unconfirmed_ack_not_retried(reply):
    request = AsyncMock(side_effect=[b"\x01\x01\x03", reply])
    r = asyncio.run(change_volume(request, "voice_volume", "low"))
    assert r.status == "write_unconfirmed" and r.write_attempted and r.after is None
    assert request.await_count == 2


@pytest.mark.parametrize("reply,status", [
    (b"\x01\x01\x03", "mismatch"),  # requested change did not appear
    (b"\x01\x02\x02", "mismatch"),  # other channel changed too
    (b"\x01\x02\x03\xff", "verified"),  # unknown trailing bytes ignored
    (b"\x09", "invalid_readback"),
    (b"\x01\x02\x00", "invalid_readback"),
])
def test_readback(reply, status):
    request = AsyncMock(side_effect=[b"\x01\x01\x03", b"\x01", reply])
    r = asyncio.run(change_volume(request, "voice_volume", "low"))
    assert r.status == status and r.write_attempted
    assert request.await_count == 3


@pytest.mark.parametrize("phase", [0, 1, 2])
def test_timeout_never_retries(phase):
    async def run():
        calls = []
        async def request(cmd):
            calls.append(cmd)
            if len(calls) - 1 == phase:
                await asyncio.sleep(1)
            return (b"\x01\x01\x03", b"\x01", b"\x01\x02\x03")[len(calls) - 1]
        r = await change_volume(request, "voice_volume", "low", timeout=0.01)
        assert r.status == "timeout" and r.write_attempted == (phase > 0)
        assert len(calls) == phase + 1
    asyncio.run(run())


@pytest.mark.parametrize("phase", [0, 1, 2])
@pytest.mark.parametrize("error,status", [(OSError, "transport_error"),
                                          (asyncio.CancelledError, "cancelled")])
def test_error_propagates_with_uncertainty(phase, error, status):
    replies = [b"\x01\x01\x03", b"\x01", b"\x01\x02\x03"]
    replies[phase] = error()
    request = AsyncMock(side_effect=replies)
    r = VolumeAttempt()
    with pytest.raises(error):
        asyncio.run(change_volume(request, "voice_volume", "low", attempt=r))
    assert r.status == status and r.write_attempted == (phase > 0)
    assert request.await_count == phase + 1


def test_stale_attempt_not_reused():
    request = AsyncMock()
    with pytest.raises(ValueError):
        asyncio.run(change_volume(request, "voice_volume", "low",
                                  attempt=VolumeAttempt(status="verified")))
    request.assert_not_awaited()


@pytest.mark.parametrize("model_name", ["KEYPAD_VISION", "KEYPAD_VISION_PRO"])
def test_prototype_over_existing_encrypted_connection(model_name):
    """Exercise the existing transport without adding a production caller."""
    from custom_components.ha_switchbot_ble.sbble import Model
    from custom_components.ha_switchbot_ble.sbble.core import connection as conn_mod
    from tests.sbble.test_transport import FakeClient
    from tests.sbble.test_vision_settings_transport import device_for

    async def run():
        device = device_for(getattr(Model, model_name))
        commands = []
        replies = iter([b"\x01\x01\x03", b"\x01", b"\x01\x02\x03"])

        def respond(command):
            commands.append(command)
            return next(replies)

        client = FakeClient(respond, True)
        establish = AsyncMock(return_value=client)
        with patch.object(conn_mod, "establish_connection", establish):
            async with device._conn.exclusive_read() as acquired:
                assert acquired

                async def request(command):
                    return await device._exchange(bytes.fromhex(command))

                result = await change_volume(request, "voice_volume", "low")
        assert result.status == "verified"
        assert commands == [bytes.fromhex(s) for s in
                            (VOLUME_READ, "570F52010C0202", VOLUME_READ)]
        assert establish.await_count == 1
        assert len(client.written) == 4
        assert not client.is_connected
        assert not device._conn.lock.locked()
        assert device._conn._timer is None

    asyncio.run(run())


@pytest.mark.parametrize("phase", [0, 1, 2])
def test_transport_value_error_is_not_misclassified(phase):
    replies = [b"\x01\x01\x03", b"\x01", b"\x01\x02\x03"]
    replies[phase] = ValueError("simulated transport error")
    attempt = VolumeAttempt()
    request = AsyncMock(side_effect=replies)
    with pytest.raises(ValueError, match="simulated transport error"):
        asyncio.run(change_volume(request, "voice_volume", "low", attempt=attempt))
    assert attempt.status == "transport_error"
    assert attempt.write_attempted == (phase > 0)
    assert request.await_count == phase + 1


@pytest.mark.parametrize("model_name", ["KEYPAD_VISION", "KEYPAD_VISION_PRO"])
@pytest.mark.parametrize("channel,value,after", [
    ("voice_volume", "low", b"\x01\x02\x03"),
    ("signal_tone_volume", "low", b"\x01\x01\x02"),
])
def test_live_path_publishes_only_after_cleanup(model_name, channel, value, after):
    from custom_components.ha_switchbot_ble.sbble import Model
    from custom_components.ha_switchbot_ble.sbble.core import connection as conn_mod
    from tests.sbble.test_transport import FakeClient
    from tests.sbble.test_vision_settings_transport import device_for

    async def run():
        device = device_for(getattr(Model, model_name))
        device.data = {"vision_voice_volume": "mute", "vision_signal_tone_volume": "medium",
                       "vision_detection_sensitivity": "high", "vision_settings_status": "complete"}
        replies = iter([b"\x01\x01\x03", b"\x01", after])
        seen = []
        def respond(command):
            seen.append(command)
            return next(replies)
        client = FakeClient(respond, True)
        published = []
        device.subscribe(lambda: published.append((client.is_connected, dict(device.data))))
        with patch.object(conn_mod, "establish_connection", AsyncMock(return_value=client)):
            await device.set_vision_volume(channel, value)
        assert seen == [bytes.fromhex(VOLUME_READ), bytes.fromhex(volume_command(channel, value)),
                        bytes.fromhex(VOLUME_READ)]
        assert device.vision_volume_report["status"] == "verified"
        assert device.data[f"vision_{channel}"] == value
        assert device.data["vision_detection_sensitivity"] == "high"
        assert device.data["vision_settings_status"] == "complete"
        assert len(published) == 1 and not published[0][0]
        assert not device._vision_reading and not device._conn.lock.locked()
    asyncio.run(run())


@pytest.mark.parametrize("replies,status,expected", [
    ([b"\x09"], "invalid_pre_read", (None, None)),
    ([b"\x01\x01\x03", b"\x09"], "write_unconfirmed", (None, None)),
    ([b"\x01\x01\x03", b"\x01", b"\x01\x02\x02"], "mismatch", ("low", "low")),
    ([b"\x01\x01\x03", b"\x01", b"\x09"], "invalid_readback", (None, None)),
])
def test_live_failure_reports_actual_or_unknown(replies, status, expected):
    from custom_components.ha_switchbot_ble.sbble import OperationError
    from tests.sbble.test_transport import FakeClient, _connect
    from tests.sbble.test_vision_settings_transport import device_for

    async def run():
        device = device_for()
        device.data = {"vision_voice_volume": "mute", "vision_signal_tone_volume": "medium",
                       "vision_detection_sensitivity": "high"}
        it = iter(replies)
        client = FakeClient(lambda _: next(it), True)
        with _connect([client]), pytest.raises(OperationError, match=status):
            await device.set_vision_volume("voice_volume", "low")
        assert device.vision_volume_report["status"] == status
        assert (device.data["vision_voice_volume"], device.data["vision_signal_tone_volume"]) == expected
        assert device.data["vision_detection_sensitivity"] == "high"
        assert not client.is_connected and not device._vision_reading
        assert len(client.written) == len(replies) + 1
    asyncio.run(run())


def test_live_busy_preserves_prior_observation():
    from custom_components.ha_switchbot_ble.sbble import OperationError
    from custom_components.ha_switchbot_ble.sbble.core import connection as conn_mod
    from tests.sbble.test_vision_settings_transport import device_for

    async def run():
        device = device_for()
        device.data = {"vision_voice_volume": "mute", "vision_signal_tone_volume": "medium"}
        old = dict(device.data)
        establish = AsyncMock()
        with patch.object(conn_mod, "establish_connection", establish):
            async with device._conn.lock:
                with pytest.raises(OperationError, match="busy"):
                    await device.set_vision_volume("voice_volume", "low")
        establish.assert_not_awaited()
        assert device.data == old
        assert device.vision_volume_report["status"] == "busy"
        assert not device.vision_volume_report["write_attempted"]
        assert not device._vision_reading
    asyncio.run(run())


def test_live_cleanup_failure_clears_values():
    from custom_components.ha_switchbot_ble.sbble.core.connection import ReadCleanupError
    from tests.sbble.test_transport import FakeClient, _connect
    from tests.sbble.test_vision_settings_transport import device_for

    async def run():
        device = device_for()
        device.data = {"vision_voice_volume": "mute", "vision_signal_tone_volume": "medium"}
        replies = iter([b"\x01\x01\x03", b"\x01", b"\x01\x02\x03"])
        client = FakeClient(lambda _: next(replies), True)
        original_disconnect = client.disconnect
        client.disconnect = AsyncMock(side_effect=OSError("simulated failure"))
        with _connect([client]), pytest.raises(ReadCleanupError):
            await device.set_vision_volume("voice_volume", "low")
        assert device.vision_volume_report["status"] == "cleanup_failed"
        assert device.vision_volume_report["write_attempted"]
        assert device.data["vision_voice_volume"] is None
        assert device.data["vision_signal_tone_volume"] is None
        assert not device._vision_reading
        assert device._conn._read_cleanup_pending
        assert client.is_connected
        client.disconnect = original_disconnect
        await device.disconnect()
        assert not client.is_connected
    asyncio.run(run())


def test_live_mutual_exclusion_and_cancel():
    from custom_components.ha_switchbot_ble.sbble import OperationError
    from tests.sbble.test_transport import FakeClient, _connect
    from tests.sbble.test_vision_settings_transport import device_for

    async def run():
        device = device_for()
        device.data = {"vision_voice_volume": "mute", "vision_signal_tone_volume": "medium"}
        client = FakeClient(lambda _: b"\x01\x01\x03", True)
        entered = asyncio.Event()
        orig = client.write_gatt_char
        async def pause(*args):
            if len(client.written) == 2:
                entered.set()
                await asyncio.Event().wait()
            await orig(*args)
        client.write_gatt_char = pause
        with _connect([client]):
            task = asyncio.create_task(device.set_vision_volume("voice_volume", "low"))
            await asyncio.wait_for(entered.wait(), 2)
            with pytest.raises(OperationError, match="already in progress"):
                await device.read_vision_settings()
            with pytest.raises(OperationError, match="already in progress"):
                await device.set_vision_volume("signal_tone_volume", "low")
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert device.vision_volume_report["status"] == "cancelled"
        assert device.vision_volume_report["write_attempted"]
        assert device.data["vision_voice_volume"] is None
        assert device.data["vision_signal_tone_volume"] is None
        assert not client.is_connected and not device._vision_reading
    asyncio.run(run())
