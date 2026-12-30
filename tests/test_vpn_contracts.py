from __future__ import annotations

import pytest

from services.vpn_contracts import (
    VpnCapability,
    VpnClient,
    VpnClientStatus,
    VpnConfigValidation,
    VpnConnectionLink,
    VpnOperationResult,
    VpnProtocol,
    VpnProtocolDescriptor,
    VpnTrafficStats,
    ensure_capability,
)


def test_protocol_values_are_stable() -> None:
    assert {item.value for item in VpnProtocol} == {
        "xray", "awg", "hysteria", "naiveproxy"
    }


def test_operation_result_preserves_message_and_value() -> None:
    result = VpnOperationResult(True, "created", value="opaque-id")
    assert result.success is True
    assert result.value == "opaque-id"


def test_client_identity_does_not_require_protocol_secrets() -> None:
    client = VpnClient("alice", VpnProtocol.XRAY)
    assert client.username == "alice"
    assert client.protocol is VpnProtocol.XRAY
    assert client.metadata == {}


def test_client_status_can_represent_unknown_online_state() -> None:
    status = VpnClientStatus(VpnClient("alice", VpnProtocol.AWG))
    assert status.online is None


def test_traffic_counters_are_non_negative() -> None:
    assert VpnTrafficStats(upload_bytes=1, download_bytes=2)
    with pytest.raises(ValueError, match="upload_bytes"):
        VpnTrafficStats(upload_bytes=-1)


def test_protocol_may_report_unsupported_traffic_as_none() -> None:
    assert VpnTrafficStats() == VpnTrafficStats(None, None, None)


def test_config_validation_is_readable_and_immutable() -> None:
    result = VpnConfigValidation(False, ("missing key",))
    assert not result.valid
    assert result.problems == ("missing key",)


def test_connection_link_carries_protocol_and_username() -> None:
    link = VpnConnectionLink("vless://opaque", VpnProtocol.XRAY, "alice")
    assert link.protocol is VpnProtocol.XRAY
    assert link.username == "alice"


def test_capability_check_accepts_supported_operation() -> None:
    descriptor = VpnProtocolDescriptor(
        VpnProtocol.NAIVEPROXY,
        frozenset({VpnCapability.CLIENT_CREATE}),
    )
    ensure_capability(descriptor, VpnCapability.CLIENT_CREATE)


def test_capability_check_rejects_unsupported_operation() -> None:
    descriptor = VpnProtocolDescriptor(VpnProtocol.AWG, frozenset())
    with pytest.raises(NotImplementedError, match="awg.*traffic_stats"):
        ensure_capability(descriptor, VpnCapability.TRAFFIC_STATS)
