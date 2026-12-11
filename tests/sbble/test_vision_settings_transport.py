"""Vision read workflow exercised through the real encrypted transport, offline."""

from __future__ import annotations

import asyncio
from datetime import UTC
from functools import partial
from unittest.mock import AsyncMock, patch

from bleak.exc import BleakError
import pytest

from custom_components.ha_switchbot_ble.sbble import MODELS, Model, OperationError
from custom_components.ha_switchbot_ble.sbble.core import connection as conn_mod
from custom_components.ha_switchbot_ble.sbble.devices.keypads import keypad_vision_base
from custom_components.ha_switchbot_ble.sbble.devices.keypads.keypad_vision_settings import (
    READS,
    SETTINGS_KEYS,
    read_settings,
)
from tests.sbble.test_transport import BLE, KEY, FakeClient, _connect

VISION = (Model.KEYPAD_VISION, Model.KEYPAD_VISION_PRO)
COMMANDS = [bytes.fromhex(command) for _, command, _ in READS]
REPLIES = [bytes.fromhex(x) for x in ("01020302", "0102", "0101", "010f", "010302", "0101")]


def device_for(model=Model.KEYPAD_VISION):
    return MODELS[model].cls(BLE, key_id="ab", encryption_key=KEY)


def client_for(replies=REPLIES):
    seen = []
    by_command = dict(zip(COMMANDS, replies, strict=True))

    def respond(command):
        seen.append(command)
        return by_command[command]

    return FakeClient(respond, True), seen


@pytest.mark.parametrize("model", VISION)
def test_manual_read_encrypted_and_released(model):
    async def run():
        device = device_for(model)
        device.merge({"battery": 68, "backlight_level": 1, "tamper_alarm": False})
        client, seen = client_for()
        establish = AsyncMock(return_value=client)
        with patch.object(conn_mod, "establish_connection", establish):
            await device.read_vision_settings()
        assert seen == COMMANDS
        assert establish.await_count == 1
        assert establish.await_args.kwargs["max_attempts"] == 1
        assert len(client.written) == 7  # existing session negotiation + six reads
        assert not client.is_connected
        assert not device._conn.lock.locked()
        assert device._conn._timer is None
        assert device.data["vision_settings_status"] == "complete"
        assert device.data["vision_settings_last_attempt"].tzinfo is UTC
        assert device.data["vision_backlight_level"] == 3
        assert device.data["vision_key_tone"] is True
        assert device.data["battery"] == 68
        assert device.data["backlight_level"] == 1
        assert device.data["tamper_alarm"] is False
        assert all(device.data[f"vision_{key}"] is not None for key in SETTINGS_KEYS)

    asyncio.run(run())


def test_refresh_clears_old_values_and_basic_info_does_not_overwrite():
    async def run():
        device = device_for()
        first, _ = client_for()
        second, seen = client_for([REPLIES[0], b"\x09", *REPLIES[2:]])
        third = FakeClient(lambda _: bytes.fromhex("014418160102000a0102030502000100"), True)
        with _connect([first, second, third]):
            await device.read_vision_settings()
            await device.read_vision_settings()
            assert device.data["vision_settings_status"] == "busy"
            assert seen == COMMANDS[:2]
            assert device.data["vision_voice_language"] is None
            assert device.data["vision_backlight_level"] == 3
            await device.update()
            assert device.data["backlight_level"] == 5
            assert device.data["vision_backlight_level"] == 3
            assert device.data["vision_voice_language"] is None
            await device.disconnect()
        assert not second.is_connected

    asyncio.run(run())


def test_existing_connection_not_interrupted():
    async def run():
        device = device_for()
        client = FakeClient(lambda _: bytes.fromhex("014418160102000a0102030502000100"), True)
        with _connect([client]):
            await device.update()
            await device.read_vision_settings()
            assert device.data["vision_settings_status"] == "busy"
            assert client.is_connected
            assert len(client.written) == 2
            await device.disconnect()

    asyncio.run(run())


def test_existing_lock_not_interrupted():
    async def run():
        device = device_for()
        establish = AsyncMock()
        with patch.object(conn_mod, "establish_connection", establish):
            async with device._conn.lock:
                await device.read_vision_settings()
                assert device.data["vision_settings_status"] == "busy"
                establish.assert_not_awaited()

    asyncio.run(run())


def test_duplicate_read_and_queued_normal_update():
    async def run():
        device = device_for()
        client, seen = client_for()
        entered, release = asyncio.Event(), asyncio.Event()
        orig = client.write_gatt_char

        async def pause(*args):
            if len(client.written) == 1:
                entered.set()
                await release.wait()
            await orig(*args)

        client.write_gatt_char = pause
        normal = FakeClient(lambda _: bytes.fromhex("014418160102000a0102030502000100"), True)
        clients = iter([client, normal])

        async def establish(*_args, **_kwargs):
            item = next(clients)
            if item is normal:
                assert not client.is_connected
            return item

        with patch.object(conn_mod, "establish_connection", establish):
            first = asyncio.create_task(device.read_vision_settings())
            await entered.wait()
            assert device.data["vision_settings_status"] == "reading"
            with pytest.raises(OperationError, match="already in progress"):
                await device.read_vision_settings()
            queued = asyncio.create_task(device.update())
            await asyncio.sleep(0)
            assert not queued.done()
            release.set()
            await first
            await queued
            assert seen == COMMANDS
            assert len(normal.written) == 2
            assert device.data["vision_settings_status"] == "complete"
            await device.disconnect()

    asyncio.run(run())


@pytest.mark.parametrize("stage", ["notify", "write", "reply"])
@pytest.mark.parametrize("cancel", [False, True])
def test_timeout_or_cancel_releases_connection(stage, cancel):
    async def run():
        device = device_for()
        client, _ = client_for()
        entered = asyncio.Event()
        original = client.write_gatt_char

        async def hang(*_args):
            entered.set()
            await asyncio.Future()

        async def no_reply(*args):
            if len(client.written) == 0:
                await original(*args)
            else:
                entered.set()

        if stage == "notify":
            client.start_notify = hang
        elif stage == "write":
            client.write_gatt_char = hang
        else:
            client.write_gatt_char = no_reply
        with _connect([client]), patch.object(
            keypad_vision_base, "read_settings", partial(read_settings, timeout=0.05)
        ):
            task = asyncio.create_task(device.read_vision_settings())
            await entered.wait()
            if cancel:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                await task
        assert not client.is_connected
        assert not device._conn.lock.locked()
        assert not device._vision_reading
        assert not device._conn._read_session
        assert device._conn._timer is None
        assert device.data["vision_settings_status"] == ("cancelled" if cancel else "timeout")

    asyncio.run(run())


def test_missing_characteristic_releases_without_cache_change():
    async def run():
        device = device_for()
        client, _ = client_for()
        client.get_characteristic = lambda _: None
        client.clear_cache = AsyncMock()
        with _connect([client]), pytest.raises(OperationError, match="transport failed"):
            await device.read_vision_settings()
        assert not client.is_connected
        client.clear_cache.assert_not_awaited()
        assert device.data["vision_settings_status"] == "transport_error"

    asyncio.run(run())


def test_disconnect_failure_not_reported_as_success():
    async def run():
        device = device_for()
        client, _ = client_for()
        client.disconnect = AsyncMock(side_effect=BleakError("disconnect failed"))
        with _connect([client]), pytest.raises(conn_mod.ReadCleanupError):
            await device.read_vision_settings()
        assert device.data["vision_settings_status"] == "cleanup_failed"
        assert not device._conn.lock.locked()
        assert not device._conn._read_session

    asyncio.run(run())


def test_disconnect_still_connected_not_reported_as_success():
    async def run():
        device = device_for()
        client, _ = client_for()
        client.disconnect = AsyncMock()
        with _connect([client]), pytest.raises(conn_mod.ReadCleanupError):
            await device.read_vision_settings()
        assert device.data["vision_settings_status"] == "cleanup_failed"

    asyncio.run(run())


def test_connection_loss_does_not_reconnect_in_batch():
    async def run():
        device = device_for()
        client, seen = client_for()
        orig = client.write_gatt_char

        async def lose(*args):
            await orig(*args)
            if len(seen) == 1:
                client.is_connected = False

        client.write_gatt_char = lose
        establish = AsyncMock(return_value=client)
        with patch.object(conn_mod, "establish_connection", establish), pytest.raises(
            OperationError, match="transport failed"
        ):
            await device.read_vision_settings()
        assert establish.await_count == 1
        assert seen == COMMANDS[:1]
        assert device.data["vision_settings_status"] == "transport_error"

    asyncio.run(run())


def test_stale_disconnect_callback_does_not_clear_new_client():
    async def run():
        device = device_for()
        first, _ = client_for()
        second, _ = client_for()
        with _connect([first, second]):
            await device.read_vision_settings()
            async with device._conn.lock:
                await device._conn.ensure_connected()
                device._conn._on_disconnected(first)
                assert device._conn.connected
            await device.disconnect()

    asyncio.run(run())


def test_queued_idle_disconnect_does_not_close_new_generation():
    async def run():
        conn = conn_mod.Connection(BLE)
        first, _ = client_for()
        second, _ = client_for()
        with _connect([first, second]):
            async with conn.lock:
                await conn.ensure_connected()
            generation = conn.generation
            await conn.disconnect()
            async with conn.lock:
                await conn.ensure_connected()
            await conn._disconnect_if_idle(generation)
            assert conn.connected
            await conn.disconnect()

    asyncio.run(run())


def test_failed_cleanup_retains_client_and_blocks_normal_read():
    async def run():
        device = device_for()
        client, seen = client_for()
        original_disconnect = client.disconnect
        client.disconnect = AsyncMock(side_effect=BleakError("disconnect failed"))
        establish = AsyncMock(return_value=client)
        with patch.object(conn_mod, "establish_connection", establish):
            with pytest.raises(conn_mod.ReadCleanupError):
                await device.read_vision_settings()
            assert device._conn._client is client
            assert device._conn._read_cleanup_pending
            with pytest.raises(conn_mod.ReadCleanupError):
                await device.update()
            assert seen == COMMANDS
            assert establish.await_count == 1
            client.disconnect = original_disconnect
            await device.disconnect()
            assert not client.is_connected
            assert not device._conn._read_cleanup_pending

    asyncio.run(run())


def test_queued_lock_waiter_takes_priority_over_manual_read():
    async def run():
        device = device_for()
        entered, release = asyncio.Event(), asyncio.Event()

        async def normal():
            async with device._conn.lock:
                entered.set()
                await release.wait()

        await device._conn.lock.acquire()
        queued = asyncio.create_task(normal())
        await asyncio.sleep(0)
        device._conn.lock.release()
        establish = AsyncMock()
        with patch.object(conn_mod, "establish_connection", establish):
            await asyncio.wait_for(device.read_vision_settings(), timeout=0.5)
            assert device.data["vision_settings_status"] == "busy"
            establish.assert_not_awaited()
        await entered.wait()
        release.set()
        await queued

    asyncio.run(run())


def test_diagnostic_retains_only_expected_fields():
    async def run():
        device = device_for()
        client, _ = client_for([REPLIES[0] + b"extra", b"\x09unexpected", *REPLIES[2:]])
        with _connect([client]):
            await device.read_vision_settings()
        report = device.vision_read_report
        assert report == {
            "status": "busy", "failed_group": "sensitivity",
            "replies": {
                "backlight": {"status": 1, "length": 9, "fields": [2, 3, 2]},
                "sensitivity": {"status": 9, "length": 11},
            },
        }
        assert "vision_read_report" not in device.data

    asyncio.run(run())
