from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime, timezone

import pytest

from services.vpn_contracts import (
    UnsupportedVpnCapabilityError,
    VpnCapability,
    VpnClient,
    VpnClientConfig,
    VpnClientCreationResult,
    VpnClientService,
    VpnClientStatus,
    VpnConfigService,
    VpnConfigValidation,
    VpnConnectionLink,
    VpnConnectionLinkService,
    VpnOperationResult,
    VpnProtocol,
    VpnProtocolDescriptor,
    VpnSecret,
    VpnTrafficStats,
    VpnTrafficStatsService,
    ensure_capability,
)


def test_protocol_values_match_application_protocol_names() -> None:
    assert {item.value for item in VpnProtocol} == {
        "vless",
        "awg",
        "hysteria",
        "naiveproxy",
    }


def test_operation_result_contains_no_untyped_secret_payload() -> None:
    result = VpnOperationResult(True, "created", code="created")
    assert result.success is True
    assert result.code == "created"


def test_secret_is_redacted_until_explicitly_revealed() -> None:
    secret = VpnSecret("generated-secret")
    assert secret.reveal() == "generated-secret"
    assert "generated-secret" not in repr(secret)
    with pytest.raises(ValueError, match="non-empty"):
        VpnSecret("")


def test_client_creation_separates_identity_and_credential() -> None:
    client = VpnClient("alice", VpnProtocol.HYSTERIA)
    result = VpnClientCreationResult(
        VpnOperationResult(True, "created"),
        client=client,
        credential=VpnSecret("password-value"),
    )
    assert result.client is client
    assert result.credential is not None
    assert "password-value" not in repr(result)


def test_failed_client_creation_cannot_return_client_material() -> None:
    client = VpnClient("alice", VpnProtocol.VLESS)
    with pytest.raises(ValueError, match="failed creation"):
        VpnClientCreationResult(
            VpnOperationResult(False, "failed"),
            client=client,
        )


def test_client_identity_does_not_invent_enabled_state() -> None:
    client = VpnClient("alice", VpnProtocol.AWG)
    assert client.enabled is None


def test_client_rejects_empty_username_and_invalid_enabled_state() -> None:
    with pytest.raises(ValueError, match="username"):
        VpnClient(" ", VpnProtocol.AWG)
    with pytest.raises(TypeError, match="enabled"):
        VpnClient("alice", VpnProtocol.AWG, enabled=1)


def test_client_status_can_represent_unknown_online_state() -> None:
    status = VpnClientStatus(VpnClient("alice", VpnProtocol.AWG))
    assert status.online is None


def test_client_status_preserves_device_count_and_last_activity() -> None:
    observed_at = datetime(2026, 12, 31, tzinfo=timezone.utc)
    status = VpnClientStatus(
        VpnClient("alice", VpnProtocol.HYSTERIA),
        online=True,
        active_connections=2,
        last_activity_at=observed_at,
        observed_at=observed_at,
    )
    assert status.active_connections == 2
    assert status.last_activity_at is observed_at


def test_client_status_requires_valid_counts_and_timezone_aware_timestamps() -> None:
    client = VpnClient("alice", VpnProtocol.VLESS)
    with pytest.raises(ValueError, match="active_connections"):
        VpnClientStatus(client, active_connections=-1)
    with pytest.raises(ValueError, match="timezone-aware"):
        VpnClientStatus(client, observed_at=datetime(2026, 12, 31))
    with pytest.raises(ValueError, match="timezone-aware"):
        VpnClientStatus(client, last_activity_at=datetime(2026, 12, 31))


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


def test_config_validation_rejects_a_single_string_as_problem_list() -> None:
    with pytest.raises(TypeError, match="sequence"):
        VpnConfigValidation(False, "not-a-problem-list")


def test_config_service_accepts_native_non_mapping_config_types() -> None:
    class AwgConfigAdapter:
        descriptor = VpnProtocolDescriptor(VpnProtocol.AWG, frozenset())

        def validate_config(self, config: str):
            return VpnConfigValidation(bool(config))

        def apply_config(self, config: str):
            return VpnOperationResult(True, "applied")

    assert isinstance(AwgConfigAdapter(), VpnConfigService)


def test_connection_link_redacts_uri_from_repr() -> None:
    link = VpnConnectionLink(
        VpnSecret("vless://secret@example.invalid"),
        VpnProtocol.VLESS,
        "alice",
    )
    assert link.uri.reveal().startswith("vless://")
    assert "secret" not in repr(link)


def test_connection_link_service_supports_multiple_inbounds() -> None:
    class MultiLinkAdapter:
        def get_connection_links(self, username: str):
            return (
                VpnConnectionLink(
                    VpnSecret("vless://first-secret@example.invalid"),
                    VpnProtocol.VLESS,
                    username,
                ),
                VpnConnectionLink(
                    VpnSecret("vless://second-secret@example.invalid"),
                    VpnProtocol.VLESS,
                    username,
                ),
            )

    adapter = MultiLinkAdapter()
    assert isinstance(adapter, VpnConnectionLinkService)
    assert len(adapter.get_connection_links("alice")) == 2


def test_client_config_redacts_exported_content_from_repr() -> None:
    config = VpnClientConfig(
        VpnProtocol.AWG,
        "alice",
        "alice.conf",
        "text/plain",
        VpnSecret("[Interface]\nPrivateKey = secret"),
    )
    assert "PrivateKey = secret" not in repr(config)
    assert "alice.conf" in repr(config)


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
            return VpnClientCreationResult(
                VpnOperationResult(True, "created"),
                client=VpnClient(username, VpnProtocol.AWG),
            )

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
