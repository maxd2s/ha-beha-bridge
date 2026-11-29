# BEHA SmartHeater Bridge — cloud option

This app connects Home Assistant to the BEHA cloud API through MQTT. It is
independent of the [local Gen 1 and Gen 2 options](README.md). Keep this app only
for heaters you intend to control through BEHA cloud.

## Install and configure

1. Install Home Assistant's Mosquitto app and configure the MQTT integration.
2. Add `https://github.com/maxd2s/ha-beha-bridge` to the app store repositories.
3. Install **BEHA SmartHeater Bridge**. It is the cloud app, not BEHA LAN Bridge
   or BEHA Gen 1 LAN Gateway.
4. In Configuration, enter `beha_email` and `beha_password`: the account used in
   the official BEHA app. Heaters must already be enrolled and online there.
5. Save, start the app, and enable **Start on boot** and **Watchdog**.
6. Check the log for MQTT connection and a successful cloud sync. Devices and
   climate entities appear through MQTT discovery.

Supervisor supplies MQTT credentials automatically. Account tokens persist in
this app's private `/data` directory. Do not enter your cloud credentials in the
local apps. Repository installs update through the HA app store; a manually copied
local installation must be updated separately. Do not run both copies.

## Controls and state

- Target temperature changes use the BEHA room API; multiple heaters in that
  room can be affected. Power commands address an individual heater.
- The bridge discovers places, rooms and heaters and polls their configuration
  every 60 seconds. Valid snapshots update names and remove deleted devices.
- Commands display optimistic state before verification. A verification sync
  is requested after five seconds; neither HTTP acceptance nor this display
  proves that the physical heater has applied a setting.
- Physical wheel target changes are not reliably represented by this cloud API.
  Use local MQTT when wheel-to-HA feedback is required.
- Child lock, control-mode selection, schedule editing and firmware flashing
  are not exposed by the cloud bridge.

Use HA's standard thermostat card for the cloud climate entities. The repository's
custom local dashboard requires child-lock entities supplied by the local apps.

## Health and reading age

The app publishes `binary_sensor.beha_bridge_health`,
`sensor.beha_bridge_last_successful_sync`, and each heater's last-reading sensor
(entity IDs can differ if renamed in HA).

- A 10-second heartbeat expires after 30 seconds; an MQTT last will marks an
  interrupted bridge connection offline.
- Heaters require both bridge and heater availability. A cloud sync older than
  180 seconds marks the bridge offline.
- A sync exceeding 120 seconds terminates the process; Supervisor's Watchdog
  must be enabled to restart it.
- Failed or malformed cloud snapshots preserve existing devices and readings.
- Last-reading timestamps come from BEHA; polling does not make old readings fresh.

## Troubleshooting

| Symptom | Check |
|---|---|
| No devices | Mosquitto, HA MQTT integration, and cloud sync log |
| Login or refresh failure | Account credentials, HA internet access, then restart the app |
| Unavailable heater | Official app connectivity and bridge health |
| Delayed display | Cloud polling and last-reading age; this is not a live local stream |
| Duplicate cloud/local controls | Disable migrated cloud entities; remove this app when migration finishes |

Token refresh is serialized and token files are replaced atomically. If a fresh
installation is needed after authentication failure, save the app configuration,
uninstall it with its data, then reinstall and enter the account credentials.
Do not delete `/data` from an unrelated terminal app: app data directories are
separate. Prefer checking the login error before discarding working credentials.

## Cloud API used by this implementation

The base is `https://behacloud.com/api`; paths below are relative to it.
Authentication uses BEHA's Azure B2C flow and refresh tokens. These are
reverse-engineered endpoints, not a promise of a public stable API.

| Operation | Method and path |
|---|---|
| Account configuration | `GET /users/configuration` |
| Heater details | `GET /heaters/{heater_id}` |
| Room target | `PATCH /places/{place_id}/rooms/{room_id}/set_target_temperature` |
| Heater on/off | `PATCH /heaters/{heater_id}/change_enabled_state` |

## Moving to local control

Follow the [migration guide](docs/MIGRATION.md) one heater at a time. The cloud
bridge has no per-heater exclusion list: disable migrated cloud entities in HA
while the app remains needed for other heaters. Once all heaters are local,
follow [cloud removal](docs/CLOUD_REMOVAL.md). Removing this HA app does not delete
your BEHA account or restore/change a heater's provisioning.
