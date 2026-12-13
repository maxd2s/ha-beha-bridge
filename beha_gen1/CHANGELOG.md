# 0.1.5

- Close a stalled heater connection after three unanswered status requests
  and a reply grace period. The heater can then open a fresh session.
- Request a new read immediately after Home Assistant MQTT reconnects. Keep
  controls unavailable until the heater reports on the current session.
- Reject writes and retries without a valid reading less than 90 seconds old.
- Expire command confirmations five seconds after the first send. Late reports
  still update the thermostat. A retry never extends the confirmation window.
- Add an optional Home Assistant connection alert blueprint for both generations.

# 0.1.4

- Request actual heater status every 30 seconds while connected, including while
  Off. Requests use only `enable_notify: [1]`; no target, mode or lock is written.
- Mark heater controls unavailable after 90 seconds without a valid report,
  even if MQTT keepalive continues. Continue read requests to allow recovery.
- Require fresh telemetry after each heater reconnect; discard polling state
  from the old session and pause polling while the HA broker is disconnected.
- Correct the gateway version advertised by MQTT discovery.

# 0.1.3

- Retry an unconfirmed power/lock command once on the same connection; cancel
  the retry when confirmed, superseded by another command, or disconnected.

- Remove the temperature companion write from power and child-lock commands.
  Gen 1 temperature writes force Heat and can conflict with an Off request.
  The existing `enable_notify` method supplies fresh confirmation without
  changing unrelated settings.

# 0.1.2

- Request an immediate confirmed report with the controller's existing
  `enable_notify: [1]` method after controls. Kitchen's measured HA round trip
  dropped from about 3.4 seconds to about 0.5 seconds, without heater firmware changes.
- Request a fresh status once after MQTT subscription, without setting the target,
  power or child lock. This establishes current state after a gateway restart.
- Keep actual readback, bounded sends, per-session snapshots and WAN isolation.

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
