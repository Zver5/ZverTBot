"""Backward-compatible public imports for the server-wide Xray routing applier."""

from services.xray.routing_applier import (
    apply_routing_policy,
    recover_pending_policy_metadata,
)

__all__ = [
    "apply_routing_policy",
    "recover_pending_policy_metadata",
]
