"""Offline tests for the new read-only settings decoder."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from custom_components.ha_switchbot_ble.sbble.devices.keypads.keypad_vision_settings import (
    READS,
    decode_setting,
    read_settings,
)


@pytest.mark.parametrize(("group", "reply", "expected"), [
    ("backlight", b"\x01\x02\x03\x01", {"backlight_mode": "auto", "backlight_level": 3, "key_tone": False}),
    ("backlight", b"\x01\x03\x05\x02\x00", {"backlight_mode": "on", "backlight_level": 5, "key_tone": True}),
    ("backlight", b"\x01\x00\x06\x03", {"backlight_mode": None, "backlight_level": None, "key_tone": None}),
    ("sensitivity", b"\x01\x03", {"detection_sensitivity": "high"}),
    ("sensitivity", b"\x01\xff", {"detection_sensitivity": None}),
    ("trigger", b"\x01\x03", {"detection_trigger": "schedule"}),
    ("trigger", b"\x01\x00", {"detection_trigger": None}),
    ("interval", b"\x01\x00", {"deactivation_interval": 0}),
    ("interval", b"\x01\x05", {"deactivation_interval": 5}),
    ("interval", b"\x01\x3c", {"deactivation_interval": 60}),
    ("interval", b"\x01\x04", {"deactivation_interval": None}),
    ("interval", b"\x01\x3d", {"deactivation_interval": None}),
    ("volume", b"\x01\x01\x04", {"voice_volume": "mute", "signal_tone_volume": "high"}),
    ("volume", b"\x01\x05\x00", {"voice_volume": None, "signal_tone_volume": None}),
    ("language", b"\x01\x01", {"voice_language": "english"}),
    ("language", b"\x01\x04", {"voice_language": "german"}),
    ("language", b"\x01\x02", {"voice_language": None}),
])
def test_decode(group, reply, expected):
    assert decode_setting(group, reply) == expected


@pytest.mark.parametrize("group,command,minimum", READS)
def test_invalid_replies(group, command, minimum):
    for length in range(minimum):
        with pytest.raises(ValueError):
            decode_setting(group, bytes([1]) * length)
    for status in range(256):
        if status != 1:
            with pytest.raises(ValueError):
                decode_setting(group, bytes([status]) + bytes(minimum - 1))


def test_unknown_group():
    with pytest.raises(ValueError):
        decode_setting("unknown", b"\x01\x01")


def test_all_reads():
    request = AsyncMock(side_effect=[b"\x01\x02\x03\x02", b"\x01\x02", b"\x01\x01", b"\x01\x0f", b"\x01\x03\x02", b"\x01\x01"])
    result = asyncio.run(read_settings(request))
    assert result.complete
    assert len(result.values) == 9
    assert [call.args[0] for call in request.await_args_list] == [command for _, command, _ in READS]
    assert all(command.startswith("570F53") for _, command, _ in READS)


@pytest.mark.parametrize("reply,error", [(b"\x09", "busy"), (b"\x06\x01", "invalid_response"), (b"", "invalid_response")])
def test_abort_after_failed_reply(reply, error):
    request = AsyncMock(side_effect=[b"\x01\x02\x03\x02", reply])
    result = asyncio.run(read_settings(request))
    assert result.error == error
    assert result.failed_group == "sensitivity"
    assert not result.complete
    assert len(result.values) == 3
    assert request.await_count == 2


def test_timeout():
    async def slow(_command):
        await asyncio.sleep(1)
        return b"\x01\x01"

    result = asyncio.run(read_settings(slow, timeout=0.001))
    assert result.error == "timeout"
    assert result.failed_group == "backlight"
    assert not result.complete


def test_cancel_propagates():
    request = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(read_settings(request))


def test_transport_failure_propagates():
    request = AsyncMock(side_effect=OSError("transport disconnected"))
    with pytest.raises(OSError):
        asyncio.run(read_settings(request))


def test_unknown_value_not_complete():
    request = AsyncMock(side_effect=[b"\x01\x02\x03\x02", b"\x01\xff", b"\x01\x01", b"\x01\x0f", b"\x01\x03\x02", b"\x01\x01"])
    result = asyncio.run(read_settings(request))
    assert result.error is None
    assert result.values["detection_sensitivity"] is None
    assert not result.complete
    assert request.await_count == 6


def test_standard_vision_v28_48_observed_settings():
    """Filtered hardware prefixes; language trailing bytes are synthetic.

    Six app-visible values were independently matched by the owner.
    Backlight and key tone are decoder expectations, not verified features.
    """
    replies = [
        bytes.fromhex("01030502"),
        bytes.fromhex("0103"),
        bytes.fromhex("0101"),
        bytes.fromhex("010f"),
        bytes.fromhex("010103"),
        bytes.fromhex("01010000"),  # Actual length 4; last two bytes unknown.
    ]
    request = AsyncMock(side_effect=replies)
    result = asyncio.run(read_settings(request))
    assert result.complete
    assert result.failed_group is None
    assert result.values == {
        "backlight_mode": "on",
        "backlight_level": 5,
        "key_tone": True,
        "detection_sensitivity": "high",
        "detection_trigger": "auto",
        "deactivation_interval": 15,
        "voice_volume": "mute",
        "signal_tone_volume": "medium",
        "voice_language": "english",
    }
    assert result.replies == {
        "backlight": {"status": 1, "length": 4, "fields": [3, 5, 2]},
        "sensitivity": {"status": 1, "length": 2, "fields": [3]},
        "trigger": {"status": 1, "length": 2, "fields": [1]},
        "interval": {"status": 1, "length": 2, "fields": [15]},
        "volume": {"status": 1, "length": 3, "fields": [1, 3]},
        "language": {"status": 1, "length": 4, "fields": [1]},
    }
    assert request.await_count == 6
