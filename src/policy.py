"""Small, deterministic security policies shared by the gateway and unit tests."""

SNAPSHOT_TTL_SECONDS = 120


def snapshot_is_valid(
    expected_snapshot_id: str | None,
    supplied_snapshot_id: str,
    created_at: float | None,
    now: float,
    ttl_seconds: int = SNAPSHOT_TTL_SECONDS,
) -> bool:
    """Return whether a snapshot is current, correctly identified and within its TTL."""
    if not expected_snapshot_id or not supplied_snapshot_id or created_at is None:
        return False
    if expected_snapshot_id != supplied_snapshot_id or ttl_seconds <= 0:
        return False
    if now < created_at:
        return False
    return now - created_at <= ttl_seconds
