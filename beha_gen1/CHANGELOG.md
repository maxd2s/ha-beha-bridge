# 0.1.1

- Document the WRF01 5.2 DHCP-renewal failure, controlled reproduction and
  per-heater infinite-lease workaround; other clients keep their existing leases.
- Pair power/child-lock requests with the current session’s confirmed target;
  preserve Off mode when locking, clear snapshots on reconnect and reject
  commands prepared for a replaced connection.
- Match captured cloud command topics with unique message IDs and destination metadata.
- Add timestamped command/readback and connection-close diagnostics without logging secrets.
- Clear pending command diagnostics on reconnect and ignore packets from replaced sessions.
- Preserve normal MQTT keepalive and heater-confirmed state. Experimental empty
  application heartbeats did not prevent renewal failures and are not shipped.

# 0.1.0

- Add a standalone WRF01 legacy TLS MQTT gateway and local bootstrap endpoint.
- Publish heater-confirmed temperature, power and child-lock controls in HA.
- Preserve actual reading timestamps and use MQTT session liveness for Gen 1.
- Reject stale/retained commands and authenticate configured devices locally.
- Support persistent HA startup, generated TLS credentials and per-heater routing.
