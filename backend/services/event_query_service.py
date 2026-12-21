"""Truy vấn event cho dashboard.

Hiện mỏng. Đây là chỗ đặt logic thống kê sau này (timeline, latency, trạng thái ghế),
để tầng HTTP chỉ lo nhận/trả dữ liệu.
"""

from typing import Any

from backend.domain.query import EventQuery
from backend.repositories import event_repository


def get_latest_events(connect_timeout: int) -> list[dict[str, Any]]:
    """Latest stored event for each seat."""
    return event_repository.latest_events(connect_timeout=connect_timeout)


def search_events(query: EventQuery, connect_timeout: int) -> list[dict[str, Any]]:
    """Filtered event history for a validated query."""
    return event_repository.query_events(
        query.start,
        query.end,
        query.seat_id,
        query.limit,
        connect_timeout=connect_timeout,
    )


def get_vision_status(connect_timeout: int) -> dict[str, Any]:
    """Return the last processing heartbeat without asserting occupancy by itself."""
    heartbeat = event_repository.latest_vision_heartbeat(connect_timeout=connect_timeout)
    if heartbeat is None:
        return {"source_id": "vision", "ts": None, "active_seat_ids": []}
    return heartbeat
