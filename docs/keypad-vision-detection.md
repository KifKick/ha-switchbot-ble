# B2 — Vision detection settings research

Development baseline: B1 b70e38094a5ddf4b59c761133378504221f14798. The initial research was read-only; subsequent implementation and successful physical trials are documented below.

## Sources

Aggro600/SwitchBot-Keypad-Manager (MIT; notice in keypad-vision-settings.md):
docs/PROTOCOL.md blob e16e74f8d41b17f81c40d266ba125a65ff951c7c,
custom_components/switchbot_keypad_manager/keypad_settings.py blob 5641cf7dbb2c5860d0b0dc765ee6478edb76abf9.
Reference hardware Vision Pro, November 2026 firmware. Existing local
keypad_vision_settings.py uses matching strict read decoders.

Official documentation:
- https://support.switch-bot.com/hc/en-us/articles/33370251138839
- https://support.switch-bot.com/hc/en-us/articles/33066333360919
- https://support.switch-bot.com/hc/en-us/articles/42715466869143
- https://uk.switch-bot.com/products/switchbot-keypad-vision

Standard Vision PIR and Pro radar are distinct hardware. Official app
recognition sensitivity affects wake-up behaviour; higher sensitivity
may help wake-up and lowering it may mitigate battery drain. Do not
assume a biometric matching threshold or physical distance mapping.
Auto/manual/custom schedule supported according to official help.
Official documentation specifies up to ten activation periods; reference
implementation reads at most three slots and rewrites all slots.
Do not implement schedule writes from this incomplete evidence.

## Initial register mapping (subsequently write-validated below)

| Group | Read | Write prefix | Expected value |
| --- | --- | --- | --- |
| Sensitivity | 570F530108 | 570F520108 | 01 low, 02 medium, 03 high |
| Trigger | 570F53010A | 570F52010A | 01 auto, 02 manual, 03 schedule |
| Interval | 570F53010B | 570F52010B | seconds; reference UI range 5–60 |

Initial observed baseline high/auto/15, raw values 03/01/0F.
Reference clamps unknown enum values and uses integer conversion for
interval. Do not copy clamping/coercion: reject unknown values and
validate actual app-supported interval choices, not merely UI bounds.
Reference retries reads and refreshes unrelated registers after a write.
Use explicit bounded exclusive connection, no automatic write retry,
fresh pre-read and verified post-read of all three detection fields.
Confirm cleanup before publishing values, preserve existing sensor IDs,
separate write diagnostics, opt-in controls. No automatic polling or
restore-state writes. Do not write unknown register 0109, fast unlock,
schedule data, credentials, alarms, or lock settings.

## Hardware evidence gates

First inspect exact app labels/options. Change sensitivity alone high
to medium, keep auto/15, return to app main screen; manual HA read
should return 02/01/0F. Restore high, repeat. Test interval separately
using a confirmed offered option, restore 15. Trigger manual test only
with owner physically available and alternative entry method; restore
auto promptly. Do not select schedule until schedule semantics understood.
Check other decoded groups unchanged, confirm physical app values and
normal face/keycode/fingerprint operation after later HA write trials.
Keep B1 active and unchanged during app-only research. No detection
setting has been changed by HA in this phase.

## Standard Vision hardware evidence — 2026-12-11

Official app screenshots supplied by owner show discrete disabling interval
choices 0, 5, 15, 30, 60 seconds. This is the cooldown following locking
or unlocking, not a camera inactivity timeout. Sensitivity options are
short/medium/long activation range (low/medium/high); trigger options
auto, manual (button activation), custom (scheduled automatic activation,
manual outside schedule). Actual app changes and manual HA reads:

| UTC | Sensitivity | Trigger | Interval | Result |
| --- | --- | --- | --- | --- |
| 18:36:13 | 02 medium | 01 auto | 0F 15 s | Complete |
| 18:37:38 | 01 low | 01 auto | 0F 15 s | Complete |
| 18:40:57 | 03 high | 01 auto | 0F 15 s | Complete; sensitivity restored |
| 18:44:53 | 03 high | 01 auto | 00 0 s | Six valid replies; decoder partial |
| 18:46:28 | 03 high | 01 auto | 05 5 s | Complete |

Other decoded fields unchanged. No HA-originated detection writes.
Zero-second read returned success status 01 and one field byte 00
(length 2), but the Stage 1 decoder _bounded(reply[1], 5, 60) returned None
and HA reported unknown with partial status, no failed group.

### Deferred reporting item — do not submit yet

Owner requested retaining this for later reporting. Standard Vision
firmware V28.48 offers 0 seconds and returns 01 00. Our Stage 1 decoder
rejected it; the B2 correction and regression tests are documented below. The reference
Keypad Manager reads the byte directly (so its decoder is not affected),
but its number control has minimum 5 and maximum 60, omitting 0 and
offering non-preset intermediate values. Recommend model-specific
supported options and include hardware evidence. Do not claim Pro's app
has the identical choices without verification. Keep current upstream
PR #7 unchanged pending separate discussion. No external issue or PR
submitted for this finding.

### Remaining app-only tests

| UTC | Sensitivity | Trigger | Interval | Result |
| --- | --- | --- | --- | --- |
| 18:50:56 | 03 high | 01 auto | 1E 30 s | Complete |
| 18:52:14 | 03 high | 01 auto | 3C 60 s | Complete |
| 18:53:57 | — | — | — | Timeout, no replies; app still on settings screen |
| 18:55:04 | 03 high | 01 auto | 0F 15 s | Complete; returned to app main screen |
| 18:56:20 | 03 high | 02 manual | 0F 15 s | Complete |
| 18:58:11 | 03 high | 01 auto | 0F 15 s | Complete; original settings restored |

Ten supported B2 values physically read-verified on standard Vision.
Custom/schedule remains deferred. All other decoded groups unchanged.
App-screen contention is consistent with observations, not proven
causation. No HA-originated detection writes. Preserve existing
read acceptance of 5–60 for other firmware/models, add valid zero;
restrict standard Vision write choices to five observed presets.
Pro controls deferred pending app-option verification. Block writes
when schedule is active rather than silently altering scheduled use.

## B2 offline implementation gate

Standard Vision only: three separate disabled-by-default configuration
selects. Initially registered after a valid detection snapshot, they now
register on every setup (see the settings entity lifecycle note in
keypad-vision-settings.md). Values remain unknown until a valid snapshot.
Sensor IDs preserved.
Schedule mode remains readable; all detection writes are blocked if
schedule mode is active. Numeric intervals are stored as integers and
converted to exact string options for the select (including zero).
Read decoder accepts zero or the previously supported 5–60 range;
write path rejects intermediate values and non-string inputs. The
three detection fields are read before and after each single targeted
write; no-op skips the write, missing/invalid acknowledgment is uncertain,
readback mismatch publishes observed values, other uncertain outcomes
clear the three values. Cleanup is required before publication. Busy
connection preserves cached values, no retries or additional polling.
Separate vision_detection_write diagnostics; no full-read timestamp change.

Offline validation: 1977 tests pass on HA 2026.11.0 and 2026.12.2;
77 added versus B1. Ruff and git diff --check pass. Entity snapshot
at that checkpoint added exactly three opt-in selects
for standard Vision only. No other entity changes. At this offline checkpoint, physical write tests, app confirmation,
restoration and access regression were still outstanding. See the completed
trial below.

## B2 physical validation — complete (2026-12-11)

Test build a33395544cb28853c4b75e9df5e742f10bba80a0 installed on standard
Vision V28.48, HA 2026.12.2. Verified 219 source files against Git tree;
prior B1 218-file installation retained separately on the HA host and a local workstation.
Config check passed; integration loaded after restart. Three new selects
registered disabled by default; enabled for trial, with conversation,
Alexa and Google Assistant exposure disabled. Entry reloaded and fresh
manual settings read populated all three controls.

| Operation | Before | After | Result |
| --- | --- | --- | --- |
| Sensitivity | High | Medium | Verified; owner app confirmed |
| Sensitivity restoration | Medium | High | Verified |
| Interval | 15 s | 0 s | Verified; owner app confirmed; HA sensor and select both 0 |
| Interval restoration | 0 s | 15 s | Verified |
| Trigger | Auto | Manual | Verified; owner app confirmed |
| Trigger restoration | Manual | Auto | Verified |

All six targeted writes verified by fresh three-field readback with
unchanged companion fields. Final full refresh 19:37:18 UTC matched
all six original response groups; original settings restored. Owner
confirmed normal facial recognition, fingerprint and passcode access.
Access method confirmation is owner-reported; HA does not independently
identify biometric methods. Do not infer separate access events from the
existing incomplete history feed.
B2 closed for standard Vision scope. Pro controls and Custom scheduling
remain deferred; no external report or modification to Stage 1 PR #7.
GitHub CI not independently verified for this branch.

## Using the controls

After a manual **Refresh settings**, enable the desired configuration selects in the device's entity settings. Enabling entities can reload the integration; refresh again if values are unknown. Select only an offered value. In Custom recognition mode or with unrecognised settings, use the official app rather than the controls. If a write is not verified, return the official app to its main screen, refresh settings and inspect the actual values before attempting another change. Do not use these controls as evidence of successful access or as a replacement for normal lock operation.
