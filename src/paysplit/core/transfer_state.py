"""Pure transfer lifecycle transition rules (INV-6, INV-7)."""

from __future__ import annotations

TRANSFER_STATES = frozenset({"pending", "processing", "success", "failed", "reversed"})
_ALLOWED: dict[str, frozenset[str]] = {
    "pending": frozenset({"processing", "failed"}),
    "processing": frozenset({"processing", "success", "failed", "reversed"}),
    "success": frozenset({"success"}),
    "failed": frozenset({"failed"}),
    "reversed": frozenset({"reversed"}),
}


def validate_transfer_transition(current: str, target: str, *, verified: bool = False) -> None:
    """Reject illegal transitions; only independently verified success reversal can regress."""
    if current not in TRANSFER_STATES or target not in TRANSFER_STATES:
        raise ValueError("Unknown transfer state.")
    if target not in _ALLOWED[current] and not (
        current == "success" and target == "reversed" and verified
    ):
        raise ValueError(f"Transfer cannot transition from {current} to {target}.")
