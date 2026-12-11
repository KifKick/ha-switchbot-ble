# Vision volume controls — B1 hardware validation

This branch is stacked on the tested Stage 1 commit
5c6e850647a8536abac39ce3fc3330ad7c67726a (upstream PR #7, not merged when
this work began). This follow-up leaves the Stage 1 PR branch unchanged.

## Evidence and scope

Aggro600/SwitchBot-Keypad-Manager (MIT) documents targeted voice and
signal-tone volume writes in docs/PROTOCOL.md and keypad_settings.py;
the author reports Vision Pro write/readback/restore testing. File blobs
e16e74f8d41b17f81c40d266ba125a65ff951c7c and
5641cf7dbb2c5860d0b0dc765ee6478edb76abf9 were reviewed. See
keypad-vision-settings.md for the retained MIT notice.
The reference uses status 01 and rereads all settings after a write.
Our prototype reads only the volume register, not credential or unrelated
settings data. Do not infer that a successful acknowledgment proves the
change was applied.

The standard Vision (owner-reported V28.48) returned the same successful
volume response in three Stage 1 reads: voice mute and signal tone medium.
Both matched the official app. At that stage no standard Vision write had been verified; see the subsequent hardware trial below.
pySwitchbot keypad_vision.py and official SwitchBotAPI-BLE keypad.md
provide no independent targeted volume write implementation. The physical
app confirms features, not write byte layout. No evidence supports changes
to alarms, lock behaviour, detection settings, credentials or schedules
in this stage.

## Design

A single explicit, bounded exclusive encrypted connection, using the
Stage 1 ownership/cleanup contract, must encompass pre-read, at most one
targeted write, and readback of both channels. An already-correct value
requires only the pre-read. Unknown values and invalid pre-read responses
prevent writes. An uncertain write outcome must not be retried blindly.
Verify both the requested value and the unchanged companion channel.
No automatic rollback; an explicit fresh observation and separate
supervised restoration are required if the outcome is uncertain.
The initial offline prototype was not called by any live integration path.
The next section describes the opt-in controls added subsequently. The timeout covers the exchanges, not cleanup;
the caller must not report success if cleanup fails. Backend retries
during connection establishment are distinct from command retries.

## Original evidence gate

Use the official app first to change voice from mute to low while leaving
signal tone medium, then read both via the already installed Stage 1
reader. Restore via the app and repeat. If independent tone mapping is
needed, test a reversible tone change separately. These are controlled
readback observations, not proof of the write command.
Before an integration-originated write, wire the helper into an
explicit model-scoped workflow and test encrypted transport, contention,
cancellation, cleanup and HA state publication. Keep new controls opt-in
until hardware confirmation, and preserve the existing sensor IDs.
Avoid automatic changes or writes to accessibility/safety-related sound
behaviour; confirm official app and normal door operation after trials.

## Standard Vision hardware observations (2026-12-11)

Controlled official-app adjustments followed by manual HA settings reads:
voice mute / tone medium (01,03), voice low / tone medium (02,03),
restored mute / medium (01,03), mute / tone low (01,02), restored mute /
medium (01,03). Both fields independently matched app observations.
All six groups were returned in each successful read; other settings
were unchanged. Across Stage 1 and B1, seven complete reads returned
42 successful group replies. During this initial read-validation phase all writes were by the owner in the official app.

App on settings page: two timeouts (20 s, zero groups), at -74 and -91
dBm. Returning to the main screen without quitting the app: subsequent
success in 2.03 and 2.53 s, at -64 and -92 dBm respectively. The second
pair controls approximately for the reported signal strength. This
supports contention but does not prove the phone holds an exclusive
connection; advertisement RSSI is not necessarily the connected link
RSSI. Return to the main screen before a manual HA settings operation.
No repeated automatic reads or retries are added.

## Opt-in controls

Two disabled-by-default configuration selects for Vision and Vision Pro.
Initially dynamic, they now register on every setup (see the settings
entity lifecycle note in keypad-vision-settings.md). Values remain
unknown until observed.
Existing sensors and unique IDs are unchanged. No restore-time writes
or additional background polling. The device shares its existing
manual-read guard and exclusive connection with the volume workflow.
Both cached volumes become unknown on uncertain outcomes; observed
readback mismatches report an error and publish actual observed values
after successful cleanup. A busy connection is not disturbed.
Full-read diagnostics continue to describe the last full settings read;
the separate volume-write report records the last explicit attempt
and only decoded volume values, outcome, and whether a write was attempted.
Never treat an acknowledgment alone as success. The supervised hardware write trial is recorded below.

## Supervised HA hardware write trial (2026-12-11)

Standard Keypad Vision, owner-reported firmware V28.48, HA Core 2026.12.2.
Exact installed integration commit de0c9269445d7ab9fed07cb4288dffd3caa17920.
All 1,900 offline tests passed on both HA 2026.11.0 and 2026.12.2 before
deployment. A verified copy of the preceding integration was retained.
After restart, both new selectors were registered disabled by default;
they were explicitly enabled, without voice-assistant exposure.
An initial refresh following the entity reload reported busy, without
performing settings exchanges. A later explicit refresh succeeded.

All times UTC. Each write's device diagnostic reported verified,
write_attempted=true, and both before/after volume fields as shown.
The owner independently confirmed the two intermediate changes in the
official app, then returned to its main screen before continuing.

| Time | Requested change | Before (voice/tone) | After (voice/tone) |
| --- | --- | --- | --- |
| 17:41:56 | Voice low | mute/medium | low/medium |
| 17:58:03 | Voice mute | low/medium | mute/medium |
| 17:58:22 | Tone low | mute/medium | mute/low |
| 18:02:46 | Tone medium | mute/low | mute/medium |

All four writes verified both channels and completed connection cleanup.
Both sensors and both selects agreed. Final full manual settings read at
18:03:01 completed all six groups; all decoded fields matched the baseline
(including the unconfirmed backlight/key-tone fields). Original volumes
were restored. No additional automatic settings reads or writes added.

Post-write access regression: owner confirmed normal keycode access,
fingerprint and facial recognition. HA recorded a complete unlock/relock
cycle at 18:21:53–18:22:10 and three more at 18:24:55–18:25:08,
18:25:19–18:25:33 and 18:25:51–18:26:02. HA confirms state transitions,
not which biometric was used for each individual cycle. Final lock
state locked, lockout and duress alarms off, volumes mute/medium.
No new integration warnings were observed after the volume trials.
Existing history-report omissions (unlock events absent despite state
transitions) also occurred before this work; investigate separately.

Scope limits: one standard Vision firmware/device tested, not every
volume level, not a physical Vision Pro trial of this implementation.
Offline simulations cover both models. Keep controls opt-in; upstream
Stage 1 PR remains separate. No access credentials, alarm settings,
detection settings or lock behaviour were changed by the trial.

## Using the controls

Press **Refresh settings** on the keypad's device page and enable the desired volume configuration selects in entity settings. Refresh again if enabling them reloads the integration. Select a supported level. If a write is not verified, refresh actual settings before retrying; the app should be on its main screen. Physical Vision Pro validation remains outstanding.
