# BEHA heaters for Home Assistant

Unofficial Home Assistant apps for **local MQTT** or **BEHA cloud** control.
Both options are maintained in this repository. Choose the connection path for
each heater; installing a bridge does not migrate the heater automatically.

## Choose your setup

| | Local Gen 2 | Local Gen 1 | Cloud |
|---|---|---|---|
| App name | BEHA LAN Bridge | BEHA Gen 1 LAN Gateway | BEHA SmartHeater Bridge |
| Verified hardware | `smartheater-mk2` 2.2 / 2.3 | WRF01 5.2, controller 1.3RC8 | Heaters enrolled in your BEHA account |
| Connection | Heater → local MQTT broker | Heater → router redirection → local TLS gateway | Heater → BEHA cloud → bridge |
| Internet during operation | Not required for heater control | Not required for heater control; local DNS/NTP required | Required |
| Target and on/off | Yes | Yes | Yes |
| Child lock | Yes | Yes | Not exposed by this bridge |
| Physical wheel target feedback | Yes | Yes | Not reliably supplied by the cloud API |
| State confirmation | Actual heater reports | Actual heater reports | Optimistic command display, followed by cloud polling |
| Setup guide | [Local migration](docs/MIGRATION.md#gen-2-direct-mqtt-over-the-existing-wi-fi) | [Local migration](docs/MIGRATION.md#gen-1-redirect-the-existing-encrypted-connection) | [Cloud setup](DOCS.md) |

The local apps can run together, with each owning its generation's devices.
During migration, the cloud app may continue serving unmigrated heaters. Disable
migrated heaters' old cloud entities to avoid duplicate controls. Once all heaters
are local, [remove the cloud installation](docs/CLOUD_REMOVAL.md).

## Install

1. On Home Assistant OS, install Mosquitto and configure the MQTT integration.
2. Add `https://github.com/maxd2s/ha-beha-bridge` under **Settings → Apps → App
   store → Repositories** (called Add-ons on older HA releases).
3. Install only the app(s) needed for your chosen setup, then follow their guide.
4. Enable **Start on boot** and **Watchdog** on the apps you use.

Local operation does not require the cloud app or a BEHA account login in HA.
Gen 1 migration initially needs private device credentials from enrollment;
Gen 2 needs individual Bluetooth provisioning. Neither path flashes firmware.
Block each heater's internet access only after its local controls pass verification.

## Documentation

- [Gen 1 and Gen 2 migration](docs/MIGRATION.md): preparation, enrollment, verification and recovery.
- [Gen 2 app](beha_lan/DOCS.md): configuration, controls, availability and the shared local dashboard.
- [Gen 1 gateway](beha_gen1/DOCS.md): TLS endpoints, controls, confirmation timing and DHCP behavior.
- [Router setup](docs/ROUTING.md): scoped routing, internet isolation and DHCP workaround.
- [iPhone helper](ios/README.md): portable Gen 2 provisioning and experimental Gen 1 Wi-Fi setup.
- [Python Bluetooth provisioning](tools/PROVISIONING.md): alternative Gen 2 setup.
- [Cloud app](DOCS.md): account setup, polling behavior and limitations.
- [Remove cloud after migration](docs/CLOUD_REMOVAL.md): retire the app and its discovery records without affecting local devices.
- [Gen 2 protocol](beha_lan/PROTOCOL.md) and [Gen 1 investigation](docs/GEN1_INVESTIGATION.md): implementation evidence and limitations.

## Local dashboard

Both local generations use the same thermostat card: equal dial sizes, native
Off/Heat controls and a child-lock button in the top-left corner. Generate it
from your own heater IDs with [the dashboard tool](tools/heaters_dashboard.py),
then follow [resource installation](beha_lan/DOCS.md#dashboard).
The card requires local child-lock entities and is not a cloud dashboard.

Use the [connection alert blueprint](docs/ALERTS.md) for a notification after
three minutes offline and a recovery message when fresh readings resume.

## Development

The cloud app lives at the repository root; `beha_lan/` and `beha_gen1/` contain
the independent local apps. Their release histories are in [cloud changelog](CHANGELOG.md),
[Gen 2 changelog](beha_lan/CHANGELOG.md) and [Gen 1 changelog](beha_gen1/CHANGELOG.md).
Credentials, heater profiles and packet captures belong outside Git.

```sh
python3 -m pip install paho-mqtt==2.1.0 requests bleak
python3 -m unittest discover -s tests -v
node --test tests/test_thermostat_card.mjs
```

See [the CI workflow](.github/workflows/tests.yml) for iPhone checks.

[MIT license](LICENSE). This project is not affiliated with BEHA.
