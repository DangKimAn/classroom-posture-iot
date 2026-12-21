# REST API contract

## `GET /api/events/latest`

Returns the latest stored posture event for each seat as a JSON array. Items
contain `event_id`, `ts`, `seat_id`, `label`, `trunk_angle`, `confidence`,
`model_version`, and nullable `occupant_id`.

## `GET /api/events`

Returns history newest first. Existing `from`, `to`, `seat_id`, and `limit`
parameters are unchanged. Items use the same fields as `/api/events/latest`.

## `GET /api/status/vision`

Returns the latest validated Vision heartbeat:

```json
{"source_id":"vision","ts":"2026-11-08T03:12:45Z","active_seat_ids":["S01"]}
```

Before the first heartbeat, return HTTP 200 with `ts: null` and an empty
`active_seat_ids` array. `ts` is UTC. Dashboard source freshness expires 10
seconds after this timestamp. `active_seat_ids` contains seats observed at
least once in the previous 10 seconds of inference.

## `POST /api/vision/control`

The dashboard server proxies this same-origin request to the API and adds the
server-only `X-Vision-Control-Token`; browser code must never receive the
token. The API accepts exactly `{"action":"start"}` or
`{"action":"stop"}` with `Content-Type: application/json` and a request body
no larger than 1024 bytes. A valid request publishes a non-retained QoS 1
command to `classroom/posture/control` and returns HTTP 202:

```json
{"accepted":true,"action":"stop","command_id":"550e8400-e29b-41d4-a716-446655440000"}
```

HTTP 400 indicates an invalid payload, 401 a missing/invalid internal token,
413 an oversized body, 415 an unsupported content type, and 503 missing token
configuration or broker failure. HTTP 202 confirms broker publication only;
it is not an acknowledgement that Vision has applied the command. Commands
are not retained, so an offline Vision process will not receive them later.
