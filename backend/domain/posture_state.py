"""Posture history transition rules, separate from MQTT delivery deduplication."""

from datetime import datetime, timedelta
from typing import Any, Mapping


NULL_ID_REPEAT_SECONDS = 30


def should_store_transition(
    previous: Mapping[str, Any] | None,
    event: Mapping[str, Any],
) -> bool:
    """Return whether an event changes a seat state or passes null-ID throttling."""
    if previous is None:
        return True
    if previous["label"] != event["label"]:
        return True

    previous_id = previous["occupant_id"]
    occupant_id = event.get("occupant_id")
    if occupant_id != previous_id:
        return True
    if occupant_id is not None:
        return False

    previous_ts = previous["ts"]
    event_ts = event["ts"]
    if isinstance(previous_ts, str):
        previous_ts = datetime.fromisoformat(previous_ts.replace("Z", "+00:00"))
    if isinstance(event_ts, str):
        event_ts = datetime.fromisoformat(event_ts.replace("Z", "+00:00"))
    return event_ts >= previous_ts + timedelta(seconds=NULL_ID_REPEAT_SECONDS)
