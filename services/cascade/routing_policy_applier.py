"""Backward-compatible public exports for the Xray routing applier.

The implementation lives in services.xray.routing_applier. Keep the legacy
cascade-facing import path without leaking implementation dependencies.
"""

from services.xray.routing_applier import (
    apply_routing_policy,
    recover_pending_policy_metadata,
)

__all__ = (
    "apply_routing_policy",
    "recover_pending_policy_metadata",
)
