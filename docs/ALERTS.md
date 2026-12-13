# Heater connection alerts

The [Home Assistant blueprint](../ha/beha-connection-alert.yaml) works with
local Gen 1 and Gen 2 heaters. It runs in Home Assistant and does not send
heater commands. Phone notifications use Home Assistant's existing notification
service. The heaters do not need internet access.

## Setup

1. Copy `ha/beha-connection-alert.yaml` to
   `/config/blueprints/automation/beha/beha-connection-alert.yaml`. Alternatively,
   import the [blueprint from GitHub](https://github.com/maxd2s/ha-beha-bridge/blob/main/ha/beha-connection-alert.yaml)
   under **Settings → Automations & scenes → Blueprints**.
2. Create one **Text** helper per heater. Give each a distinct name, leave
   the initial value unset and allow at least 32 characters. The helper keeps
   track of the current incident across restarts. Do not share helpers.
3. Create one automation per heater from **BEHA heater connection alerts**.
   Select that heater's `binary_sensor.beha_lan_<id>_connection`,
   `sensor.beha_lan_<id>_last_reading` and its text helper. Supply a room
   name and a notification action such as `notify.mobile_app_your_phone`.
   The default action creates a persistent notification in Home Assistant.
   Customize both messages if desired.
4. With a connected heater, confirm the helper changes to `ok` within 15 seconds.
   Inspect the automation trace if it does not.

## Behavior

- The automation checks each connection or reading change and every 15 seconds.
  A connection must be on with a valid reading less than 90 seconds old.
- The helper stores the first observed outage time. Changes between off, unknown
  and unavailable keep that time. A short interruption clears silently.
- Once the outage lasts at least three minutes, one notification is sent and
  the helper becomes `alerted`. The timer starts when the connection becomes
  unusable. For a silent heater this can be 90 seconds after its last reading.
- A fresh reading and a connected state clear the incident. Only a previously
  alerted incident generates a recovery notification. An old retained timestamp
  cannot clear an alert.
- If the notification action fails, the marker stays unchanged for the next
  check. A successful service call means HA accepted the notification. Delivery
  still depends on the phone and its notification settings.

To test without interrupting a real heater, use a separate automation and helper
with test connection and timestamp entities. Simulate a short outage, then one
lasting over three minutes. Confirm a single alert, set the connection to on
with an old timestamp, then provide a fresh timestamp. Only the last step
should send a recovery notification. Remove the test automation and helper.
