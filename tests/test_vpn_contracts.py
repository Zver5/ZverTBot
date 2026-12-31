from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime, timezone

import pytest

from services.vpn_contracts import (
    VpnCapability,
    VpnClient,
    VpnClientService,
    VpnClientStatus,
    VpnConfigValidation,
    VpnConnectionLink,
    VpnOperationResult,
    VpnProtocol,
    VpnProtocolDescriptor,
    VpnTrafficStats,
    VpnTrafficStatsService,
    UnsupportedVpnCapabilityError,
    ensure_capability,
)


def test_protocol_values_match_application_protocol_names() -> None:
    assert {item.value for item in VpnProtocol} == {
        "vless",
        "awg",
        "hysteria",
        "naiveproxy",
    }


def test_operation_result_redacts_generated_values_from_repr() -> None:
    result = VpnOperationResult(True, "created", value="generated-secret")
    assert result.success is True
    assert result.value == "generated-secret"
    assert "generated-secret" not in repr(result)


def test_client_metadata_is_copied_and_read_only() -> None:
    source = {"region": "de"}
    client = VpnClient("alice", VpnProtocol.VLESS, metadata=source)

    source["region"] = "us"

    assert client.metadata["region"] == "de"
    with pytest.raises(TypeError):
        client.metadata["region"] = "us"


def test_client_rejects_empty_username_and_invalid_metadata() -> None:
    with pytest.raises(ValueError, match="username"):
        VpnClient(" ", VpnProtocol.AWG)
    with pytest.raises(TypeError, match="strings"):
        VpnClient("alice", VpnProtocol.AWG, metadata={"port": 443})


def test_client_status_can_represent_unknown_online_state() -> None:
    status = VpnClientStatus(VpnClient("alice", VpnProtocol.AWG))
    assert status.online is None


def test_client_status_requires_timezone_aware_timestamp() -> None:
    client = VpnClient("alice", VpnProtocol.VLESS)
    with pytest.raises(ValueError, match="timezone-aware"):
        VpnClientStatus(client, observed_at=datetime(2026, 12, 31))


def test_traffic_counters_are_non_negative_integers() -> None:
    assert VpnTrafficStats(upload_bytes=1, download_bytes=2)
    with pytest.raises(ValueError, match="upload_bytes"):
        VpnTrafficStats(upload_bytes=-1)
    with pytest.raises(TypeError, match="upload_bytes"):
        VpnTrafficStats(upload_bytes=True)
    with pytest.raises(TypeError, match="download_bytes"):
        VpnTrafficStats(download_bytes=1.5)


def test_traffic_timestamp_is_timezone_aware() -> None:
    observed_at = datetime(2026, 12, 31, tzinfo=timezone.utc)
    assert VpnTrafficStats(observed_at=observed_at).observed_at is observed_at


def test_unavailable_traffic_is_not_reported_as_zero() -> None:
    stats = VpnTrafficStats()
    assert stats.upload_bytes is None
    assert stats.download_bytes is None


def test_config_validation_freezes_problems_and_checks_consistency() -> None:
    problems = ["missing key"]
    result = VpnConfigValidation(False, problems)
    problems.append("changed later")

    assert result.problems == ("missing key",)
    with pytest.raises(ValueError, match="valid config"):
        VpnConfigValidation(True, ("warning treated as a problem",))


def test_connection_link_redacts_uri_from_repr() -> None:
    link = VpnConnectionLink(
        "vless://secret@example.invalid",
        VpnProtocol.VLESS,
        "alice",
    )
    assert link.uri.startswith("vless://")
    assert "secret" not in repr(link)


def test_descriptor_is_immutable_and_normalizes_capabilities() -> None:
    descriptor = VpnProtocolDescriptor(
        VpnProtocol.NAIVEPROXY,
        {VpnCapability.CLIENT_CREATE},
    )
    assert descriptor.supports(VpnCapability.CLIENT_CREATE)
    with pytest.raises(FrozenInstanceError):
        descriptor.protocol = VpnProtocol.AWG


def test_core_client_protocol_does_not_require_optional_telemetry() -> None:
    class MinimalClientAdapter:
        descriptor = VpnProtocolDescriptor(VpnProtocol.AWG, frozenset())

        def list_clients(self):
            return ()

        def create_client(self, username):
            return VpnOperationResult(True, "created")

        def delete_client(self, username):
            return VpnOperationResult(True, "deleted")

        def rename_client(self, old_name, new_name):
            return VpnOperationResult(True, "renamed")

    adapter = MinimalClientAdapter()
    assert isinstance(adapter, VpnClientService)
    assert not isinstance(adapter, VpnTrafficStatsService)


def test_capability_check_accepts_supported_operation() -> None:
    descriptor = VpnProtocolDescriptor(
        VpnProtocol.NAIVEPROXY,
        frozenset({VpnCapability.CLIENT_CREATE}),
    )
    ensure_capability(descriptor, VpnCapability.CLIENT_CREATE)


def test_capability_check_rejects_unsupported_operation_explicitly() -> None:
    descriptor = VpnProtocolDescriptor(VpnProtocol.AWG, frozenset())

    with pytest.raises(UnsupportedVpnCapabilityError) as error:
        ensure_capability(descriptor, VpnCapability.TRAFFIC_STATS)

    assert error.value.protocol is VpnProtocol.AWG
    assert error.value.capability is VpnCapability.TRAFFIC_STATS
