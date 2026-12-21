# Data contract: posture events and Vision heartbeat

This document is the module-facing contract for MQTT and PostgreSQL.

## Posture event

Topic: `classroom/posture/events`. Payload is one JSON object:

```json
{
  "event_id": "uuid",
  "ts": "2026-11-08T03:12:45Z",
  "seat_id": "S01",
  "label": "leaning",
  "angles": {"trunk": 18.4},
  "confidence": 0.91,
  "model": "yolov8n-pose",
  "occupant_id": "trk-a1b2c3d4e5f6-7"
}
```

`occupant_id` is optional for compatibility and accepts `string | null` matching
`[A-Za-z0-9_-]{1,32}`. It is a short-lived anonymous tracker code scoped to a
Vision process session. It must not encode or map to a student's identity.
Legacy messages without it are treated as null. QoS 1 and non-retained messages
are used, matching existing posture events.

The history stores a new state when the seat's occupant tracking code changes
or the posture label changes. When the code is null, same-label repetitions are
rate-limited to at most one stored event per 30 seconds because identity cannot
be inferred safely. `event_id` remains the delivery deduplication key.

PostgreSQL `posture_events` adds nullable `occupant_id TEXT`; migration 003
installs a format check. Existing rows remain null.

## Vision heartbeat

Topic: `classroom/posture/heartbeat`. Payload:

```json
{
  "source_id": "vision",
  "ts": "2026-11-08T03:12:45Z",
  "active_seat_ids": ["S01", "S02"]
}
```

`active_seat_ids` lists seat IDs assigned to poses observed during the previous
10 seconds of completed inference frames. An empty list means no seat was
observed during that window. The heartbeat indicates recent pipeline processing; it does
not independently assert a person's identity or occupancy. Vision publishes at
most every two seconds, QoS 1, non-retained. PostgreSQL stores one latest row in
`vision_heartbeats` per fixed source ID. Older timestamps cannot replace newer
state. Heartbeats never enter posture history.

## Vision pipeline control

Topic: `classroom/posture/control`. Only the backend publishes commands, with
QoS 1 and `retain=false`; Vision subscribes with QoS 1. The exact payload is:

```json
{"command_id":"550e8400-e29b-41d4-a716-446655440000","action":"stop"}
```

`command_id` is a canonical UUID used to ignore duplicate deliveries in the
current Vision process. `action` is `start` or `stop`. Stop closes Vision's
camera stream, prevents further inference and suppresses event/heartbeat
publishing. Start reopens the configured source and resets in-memory posture
tracking state. Commands are not retained or persisted, so an offline Vision
process does not receive an earlier command when it reconnects. This controls
the Vision pipeline; it does not switch off ESP32-CAM hardware power.

## REST

`GET /api/events/latest` and `GET /api/events` include `occupant_id` in each
event item, null for old rows. `GET /api/status/vision` returns:

```json
{"source_id":"vision","ts":"2026-11-08T03:12:45Z","active_seat_ids":["S01"]}
```

Before the first heartbeat, it returns `{"source_id":"vision","ts":null,
"active_seat_ids":[]}`. Dashboard freshness threshold is 10 seconds and is
based on heartbeat time and seat membership in `active_seat_ids`, not event age.

## Decisions and assumptions

- D-04 selects a separate Vision heartbeat with observed seat IDs.
- QoS 1 and non-retained heartbeat follow the existing D-10 default proposal;
  D-10 remains open for group confirmation.
- D-12 selects the non-retained QoS 1 control topic and authenticated
  same-origin API proxy. These control settings are scoped to D-12 and do not
  close the broader D-10 decision.
