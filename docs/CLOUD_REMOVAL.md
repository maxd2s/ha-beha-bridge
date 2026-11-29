# Remove the cloud app after local migration

Use this procedure only after all intended heaters have working local target,
power, child-lock and wheel feedback, including verification with WAN blocked.
For a mixed installation, keep the cloud app for unmigrated heaters and disable
only the migrated heaters' old cloud entities.

## Retire the app

1. Update dashboards, automations, scripts and scenes to use the local entities.
   Check entity IDs and device targets; older cloud display names may be misleading.
2. Stop **BEHA SmartHeater Bridge**, then uninstall it and remove its app data.
   This deletes that installation's account configuration and cached tokens.
   Keep **BEHA LAN Bridge**, **BEHA Gen 1 LAN Gateway**, Mosquitto and HA's MQTT
   integration installed and running.
3. If the cloud app was manually copied into the local apps directory, remove
   only that app's source directory. Also remove obsolete cloud deployment
   staging folders if present. Do not delete local gateway data or the shared
   `www/beha-thermostat-card.js` resource.

Uninstalling a publisher does not automatically erase its retained MQTT discovery
records. Clear them after stopping it, otherwise it can recreate the old entities.

## Clear only cloud MQTT records

Use HA's `mqtt.publish` action with an empty payload, `retain: true` and `qos: 1`.
For each migrated heater, substitute its 12-character device ID below. MQTT topic
names are not HA entity IDs; renaming an entity does not rename its topic.

| Cloud records | Exact topic pattern |
|---|---|
| Climate discovery | `homeassistant/climate/beha_<id>/config` |
| Reading discovery | `homeassistant/sensor/beha_<id>_last_reading/config` |
| Old state | `beha/<id>/state` |
| Old availability | `beha/<id>/availability` |
| Old reading | `beha/<id>/last_reading` |
| Any old retained target command | `beha/<id>/set` |
| Any old retained power command | `beha/<id>/mode/set` |

Example for one discovery record:

```yaml
action: mqtt.publish
data:
  topic: homeassistant/climate/beha_001122334455/config
  payload: ""
  retain: true
  qos: 1
```

After removing the entire cloud app, also clear these exact topics:

```text
homeassistant/binary_sensor/beha_bridge_health/config
homeassistant/sensor/beha_bridge_last_sync/config
beha/bridge/availability
beha/bridge/last_sync
```

Never clear `beha_lan/`, `beha_gen1/`, local discovery records or raw
`devices/<id>/...` topics as part of cloud removal. Local and cloud names are
similar but their namespaces are separate. Publish to exact topics, not wildcards.

HA normally removes MQTT entities when their discovery record is deleted. Remove
any remaining unavailable cloud entities and empty cloud devices from the registry
through Settings. Identify cloud heater unique IDs as `beha_<id>_climate` or
`beha_<id>_last_reading`; local IDs contain `beha_lan_`. Do not delete a device that
still owns local entities.

## Verify

- The cloud app is absent from installed apps and cannot start on boot.
- Cloud entities, bridge diagnostics and empty devices are gone.
- Both installed local apps remain running, with healthy bridge entities.
- Each local heater is connected and the dashboard still references its local entity.
- Per-heater WAN blocks, and Gen 1 NAT/NTP/DHCP rules, remain in place.

Keep the repository installed if you want local app updates. Its cloud app may
still appear as an available store option; this is not an installed or running
cloud instance. Historical HA recorder data and whole-system backups are not
live controls and need not be erased to operate locally. This procedure does not
delete your account or heaters from BEHA's service.
