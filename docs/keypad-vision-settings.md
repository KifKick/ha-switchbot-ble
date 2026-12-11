# Vision settings — manual read development

This document records the Stage 1 read-only implementation. For the subsequent opt-in controls, see [volume](keypad-vision-volume.md) and [recognition settings](keypad-vision-detection.md). The manual refresh and existing diagnostic entities remain available.

Baseline: KifKick/ha-switchbot-ble 1.1.0, commit 797d60159d199dc61c578054f5e863e5e0fdf008.
The feature branch now wires the decoder to the existing encrypted BLE
transport and the Home Assistant catalogue. It has not been deployed or
tested on hardware. No configuration writes, credential operations, pairing
changes, or new background settings reads. It is not a release.

## Evidence

- [Aggro600 protocol notes](https://github.com/Aggro600/SwitchBot-Keypad-Manager/blob/main/docs/PROTOCOL.md)
  and [settings implementation](https://github.com/Aggro600/SwitchBot-Keypad-Manager/blob/main/custom_components/switchbot_keypad_manager/keypad_settings.py):
  detailed settings reads verified by that author on Vision Pro; standard
  Vision compatibility still unconfirmed. Six comfort-setting read groups
  (backlight, sensitivity, trigger, interval, volume, language) only.
- [PySwitchbot Vision implementation](https://github.com/sblibs/pySwitchbot/blob/main/switchbot/devices/keypad_vision.py)
  (blob ef824ebdba25e18f051bee8a7b4961bd3c1b931f) and
  [tests](https://github.com/sblibs/pySwitchbot/blob/main/tests/test_keypad_vision.py)
  (blob a6d7b922b8990ab13538e7f70d280f1e1fa15f59): basic-information support
  and tests for both models; not independent confirmation of the six
  extended reads.
- [Home Assistant core](https://github.com/home-assistant/core/blob/dev/homeassistant/components/switchbot/services.py):
  a response-only get_keypad_info action exists on the reviewed development
  branch, but it uses the native integration and is not equivalent to this
  extended settings reader. Its release availability has not been established.
- [Official BLE documentation](https://github.com/OpenWonderLabs/SwitchBotAPI-BLE/blob/latest/devicetypes/keypad.md)
  describes advertisements; it does not independently establish the six
  extended settings replies.

## Validation and limitations

A valid read must contain status 1 and sufficient payload bytes. Unknown
field values remain unknown; do not clamp values. A malformed or busy reply
stops the sequence, returning partial results; unknown field values do not
prevent other independent groups being decoded. No reply is classified as
unsupported without device evidence. The interval 5–60 and backlight 1–5
are reference UI ranges, not proven firmware limits on both models.
The default 20-second asynchronous timeout is a provisional test limit,
not a guaranteed hardware cleanup time. The exclusive read workflow owns the connection lock, does not retry
settings commands or reconnect mid-read, and attempts explicit disconnect.
Transport exceptions other than timeout and external cancellation propagate.
Fresh attempt results are separate from the library's merge cache.

The original basic-info parser interprets firmware as one byte / 10
(maximum 25.5), so it cannot represent a user-reported app version such as
28.48. Do not expose that decoded number as the app version without
hardware evidence. Similarly, both base libraries use truthiness for the
tamper configuration byte, whereas the reference distinguishes 1 and 2.
This increment leaves the existing basic-info parser unchanged, including
its recorded regression snapshots. Do not infer any security configuration
from the new comfort settings.

## Manual workflow (development only)

The button appears immediately; no automatic settings refresh is registered.
A busy connection or lock is not interrupted. If an existing basic-info read
has left the connection open, wait for its normal idle disconnect and retry.
A second concurrent refresh is rejected. Six documented settings reads use
the existing encrypted exchange under one connection lock. No new pairing,
clock synchronisation or credential requests are introduced by this action.
Existing sequence-triggered basic reads may queue and run after the manual
workflow releases the lock. The 20-second read deadline includes connection
establishment; the explicit disconnect gets a separate five-second budget.
The retry connector's max_attempts=1 does not prohibit its internal transient
error handling. Timeout/cancellation cleanup depends on the Bluetooth backend;
disconnect failure is reported, not treated as proof the physical link closed.

Settings are namespaced with vision_ to avoid being overwritten by existing
basic-information or advertisement reads. Valid values create dynamic
diagnostic entities. Failed/unknown reads replace earlier values with unknown,
not stale values. Status and last attempt completion time are always present
(the timestamp is not a successful-read guarantee). No persistent cache.
Initial values are unknown after restart until another manual read.
The existing basic-info firmware and tamper decoders are untouched.

Cross-check: HA 2026.11.0's ESPHome manifest pins bleak-esphome 4.0.0.
The backend's connect cancellation path abandons an attempt, and disconnect
includes slot settlement. HA's Bluetooth wrapper and the installed Bleak
BlueZ backend also contain cancellation cleanup. This is source-level
evidence, not proof of proxy release on our hardware. The connection
library now guards delayed old-client disconnect callbacks and queued idle
disconnect tasks against clearing a newer connection.

Tests cover both model classes using a simulated encrypted GATT client,
exact read count, no extra commands, status, stale values, concurrent reads,
existing connection ownership, basic read queued behind manual read,
timeout/cancellation during setup and exchange, lost connection, cleanup
failure, catalogue translations and dynamic entity creation.
Hardware compatibility, latency, proxy slot release and normal keypad
operation still require a supervised test before upstream submission.

## Reference attribution

Protocol reference from Aggro600/SwitchBot-Keypad-Manager. The following
upstream MIT notice is retained:

MIT License

Copyright (c) 2026 Aggro600

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Pre-deployment review

The manual read now respects a queued connection-lock waiter and refuses to
reuse an uncertain connection after a failed explicit disconnect. If the
backend still reports connected, the client handle is retained for cleanup;
a later ordinary request cannot silently open or reuse that link. This is
local to the affected device, not a global Bluetooth lock. Backend state
is not proof that the physical proxy slot is free. A reported cleanup
failure is a stop condition for the supervised trial.

The existing config-entry diagnostic download now includes a separate
vision_settings_read summary: response status, length and only the defined
field bytes of successful allowlisted settings replies, plus failed group
and workflow status. Unexpected payloads and trailing bytes are omitted.
No keys, PINs, biometric records or full packet dumps are added to this
summary. Do not enable broad decrypted Bluetooth logging for this trial.
The original diagnostics entry and advertisement sections are unchanged;
extract only the new summary when sharing results. The panel continues to
classify both Vision models as before.

No experimental release tag or HACS publication is required for the
supervised local trial. First back up the installed integration directory
and Home Assistant configuration, preserve config entries and device
registrations, then compare the installed files to the baseline.

## Standard Vision physical validation (2026-12-11)

Tested commit 8445031faea92b74c7f7601d337a90d7d3fafcf7 on a standard
Keypad Vision (owner-reported firmware V28.48), Home Assistant Core
2026.12.2. The six allowlisted reads returned success and the workflow
reported complete in approximately 2.27 seconds (HA button timestamp to
settings status publication, not measured radio airtime). Nine dynamic
entities appeared; the original device registry entries remained intact.
No settings writes or lock commands were issued.

The following are filtered successful response prefixes (status plus
documented field bytes), not full packets. Trailing bytes were deliberately
not captured. The owner independently compared the visible app settings.

| Group | Observed prefix | Full reply length | Decoded values | App comparison |
| --- | --- | ---: | --- | --- |
| Backlight | 01 03 05 02 | 4 | mode on, brightness 5, key tone on | All three absent from app; semantics unverified |
| Sensitivity | 01 03 | 2 | high | Matches |
| Trigger | 01 01 | 2 | auto | Matches |
| Interval | 01 0F | 2 | 15 seconds | Matches |
| Volume | 01 01 03 | 3 | voice mute, signal medium | Both match |
| Language | 01 01 | 4 | English | Matches |

Six of six app-visible fields matched, with three additional fields not
available for app comparison. A successful reply does not establish
functional support for each field. In particular, [SwitchBot support](https://support.switch-bot.com/hc/en-us/articles/36745040862487-Is-It-Possible-To-Keep-SwitchBot-Keypad-Vision-Backlight-on-at-All-Times)
explicitly says the standard Vision cannot be set to remain constantly
illuminated. The decoded mode "on" must not be described as proven
continuous illumination. These three experimental values should not be
offered as writable controls; consider suppressing or disabling their
entities by default on standard Vision before upstream submission.

The language reply was four bytes long; its unknown final two bytes were
not retained. Tests use synthetic padding for these bytes and check that
only the confirmed prefix is decoded and captured. This is a regression
fixture based on filtered observations, not a full BLE packet recording.

All 1844 pre-trial Python tests passed under both HA 2026.11.0 and
2026.12.2. The first physical read reported no cleanup failure and the
keypad remained connectable. The lock remained available but its last
reported state preceded the read; physical lock/keypad operation and
actual proxy slot release have not yet been independently verified.
Repeatability, broader firmware/model coverage and upstream validation
remain pending. No device identifiers, credentials or raw packets are
included in this evidence.

## Physical operation and repeatability follow-up (2026-12-11)

The owner successfully operated the lock manually, locked from outside,
unlocked with a fingerprint, and used the official app to enrol another
face. Initial face recognition failed with an app warning to clean the
sensor; after cleaning, face unlocking succeeded and the door was locked
from inside. This is owner-reported functional evidence, not independent
identification of biometric methods by HA. The recorder saw lock and door
transitions but did not capture every reported operation separately; the
existing lock history event remained unknown. No keypad/lock availability
loss or new relevant integration warning was observed in the examined
interval. Lock signal varied from -87 to -39 dBm. The cause of the initial
face recognition failure was not independently isolated.

Two further manual reads after the physical test both reported complete,
with all six filtered response groups identical to the first observation.
HA button-to-status elapsed times were about 1.48 and 3.41 seconds,
compared with 2.27 seconds on the initial read. No cleanup failure was
reported. This is a limited single-device repeatability test, not a
long-term reliability or physical proxy-slot-release measurement.

## Model-specific presentation

On standard Vision, the three app-unverified fields are now disabled by
default in the entity catalogue. The decoder, diagnostic report, unique
IDs and transport remain unchanged. On Vision Pro the existing defaults
are unchanged, based on the reference implementation rather than local
hardware validation. A user's existing registry enable/disable choices
are not migrated or overwritten by this default; the trial installation
can retain its already-registered diagnostics until the user chooses
otherwise. The six app-confirmed standard Vision settings remain enabled
by default, and all settings remain read-only.

## Settings entity lifecycle (follow-up)

The initial implementation created settings diagnostics dynamically, after
each value was first observed. After an integration reload or HA restart
the registry remembered those entities but the integration had not
recreated them, so HA displayed a misleading "no longer being provided"
warning. This was reproduced on standard Vision V28.48 with the tested
B2 build: all integration files matched, status was not_read, and a
manual refresh restored the existing entities and all six settings groups.

Both Vision models now register their model-specific settings entities
at every setup, including the opt-in configuration selects. Existing
unique IDs, names, categories and enabled defaults are unchanged.
The three app-unverified standard Vision diagnostics remain disabled
by default; Pro recognition controls remain excluded. Before a read,
values are unknown rather than stale or fabricated. A disconnected
device can still legitimately be unavailable. No settings are restored
from the HA state cache, read automatically or written during setup.
Use Refresh settings to retrieve current values; explicit control
actions still use the existing validated pre-read/write/readback path.
The change is confined to Vision catalog registration, not the shared
dynamic-entity mechanism used by other models.
