"""What the hubs with a temperature / humidity sensor share (docs/hubs.md).

Manufacturer data, as the SwitchBot app 10.12 reads it (Hub 2, Hub Mini Matter, Hub 3):

* ``mfr[12]`` bit 5: Hub 2 / Hub Mini Matter: the sensor cable is not connected;
  Hub 3: sensor error. The app then shows no reading.
* ``mfr[12]`` bits 0-4: light level (Hub 2 and Hub 3)
* ``mfr[13]`` bits 6-7: temperature alert, bits 4-5: humidity alert (0 none,
  1 below the low limit, 2 above the high limit, 3 not known (?))
* ``mfr[13..15]``: the meters' 3 temperature / humidity bytes
  (sensors/thermo_hygrometer_base.decode_climate); ``mfr[15]`` bit 7: the hub
  shows °F

Service data (Hub 2, Hub Mini Matter): ``svc[1]`` bit 5: newer firmware that
encrypts its commands.
"""

from __future__ import annotations

from typing import Any

from ..sensors.thermo_hygrometer_base import decode_climate

# alert state of the advertisement; what 3 means is not known (?)
ALERT_STATES = {0: "none", 1: "low", 2: "high", 3: "other"}
TEMPERATURE_UNITS = {1: "celsius", 2: "fahrenheit"}


def parse_hub_climate(mfr: bytes | None) -> dict[str, Any]:
    """Sensor flag, alerts, display unit and (when the sensor works) the reading."""
    if not mfr or len(mfr) < 16:
        return {}
    data: dict[str, Any] = {
        "climate_sensor_fault": bool(mfr[12] & 0x20),
        "temperature_alert": ALERT_STATES[mfr[13] >> 6],
        "humidity_alert": ALERT_STATES[(mfr[13] >> 4) & 0x03],
        "temperature_unit": TEMPERATURE_UNITS[2 if mfr[15] & 0x80 else 1],
    }
    if not data["climate_sensor_fault"]:
        # the flag marks a missing sensor, so 0.0 °C / 0 % is a real reading
        climate = decode_climate(mfr[13:16], drop_zero=False)
        data |= {"temperature": climate["temperature"] + 0.0, "humidity": climate["humidity"]}
    return data


def parse_encrypted_flag(service: bytes | None) -> dict[str, Any]:
    """Hub 2 / Hub Mini Matter: newer firmware encrypts the commands."""
    return {"encrypted": bool(service[1] & 0x20)} if service and len(service) >= 2 else {}
