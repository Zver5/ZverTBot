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
    VpnClientListService,
    VpnClientProvisionService,
    VpnClientService,
    VpnClientStatus,
    VpnConfigValidation,
    VpnConfigValidationService,
    VpnConnectionLink,
    VpnCredentialRotationResult,
    VpnOperationResult,
    VpnOperationStatus,
    VpnProtocol,
    VpnProtocolDescriptor,
    VpnSecret,
    VpnTrafficStats,
    VpnTrafficStatsService,
    ensure_capability,
)


def test_protocol_values_match_application_client_protocol_names() -> None:
    assert {item.value for item in VpnProtocol} == {
        "vless",
        "awg",
        "hysteria",
        "naiveproxy",
    }


def test_operation_result_distinguishes_complete_partial_and_recovery_states() -> None:
    success = VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created")
    partial = VpnOperationResult(
        VpnOperationStatus.PARTIAL,
        "mutation committed but delivery failed",
        details=["new link could not be generated"],
    )
    recovery = VpnOperationResult(
        VpnOperationStatus.RECOVERY_REQUIRED,
        "journal recovery required",
        reconciliation_id="recovery-123",
    )

    assert success.success is True
    assert partial.success is False
    assert recovery.recovery_required is True
    assert partial.details == ("new link could not be generated",)


def test_recovery_required_operation_requires_durable_reconciliation_id() -> None:
    with pytest.raises(ValueError, match="reconciliation_id"):
        VpnOperationResult(
            VpnOperationStatus.RECOVERY_REQUIRED,
            "journal recovery required",
        )

    result = VpnOperationResult(
        VpnOperationStatus.RECOVERY_REQUIRED,
        "journal recovery required",
        reconciliation_id="recovery-123",
    )
    assert result.reconciliation_id == "recovery-123"


def test_reconciliation_id_is_only_valid_for_recovery_required() -> None:
    with pytest.raises(ValueError, match="only valid"):
        VpnOperationResult(
            VpnOperationStatus.PARTIAL,
            "delivery failed",
            reconciliation_id="not-a-recovery-record",
        )


def test_operation_result_freezes_details_and_rejects_string_details() -> None:
    details = ["one"]
    result = VpnOperationResult(
        VpnOperationStatus.FAILED,
        "failed",
        details=details,
    )
    details.append("two")
    assert result.details == ("one",)

    with pytest.raises(TypeError, match="sequence"):
        VpnOperationResult(
            VpnOperationStatus.FAILED,
            "failed",
            details="not-a-list",
        )


def test_operation_result_rejects_invalid_status() -> None:
    with pytest.raises(TypeError, match="status"):
        VpnOperationResult("success", "created")


def test_secret_is_redacted_until_explicitly_revealed() -> None:
    secret = VpnSecret("generated-secret")
    assert secret.reveal() == "generated-secret"
    assert "generated-secret" not in repr(secret)
    with pytest.raises(ValueError, match="non-empty"):
        VpnSecret("")


def test_successful_awg_creation_requires_assigned_address() -> None:
    with pytest.raises(ValueError, match="assigned_address"):
        VpnClientCreationResult(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created"),
            client=VpnClient("alice", VpnProtocol.AWG),
        )


def test_committed_awg_creation_requires_config_snapshot() -> None:
    with pytest.raises(ValueError, match="client_config snapshot"):
        VpnClientCreationResult(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created"),
            client=VpnClient("alice", VpnProtocol.AWG),
            assigned_address="10.66.66.8",
        )


def test_successful_non_awg_creation_requires_generated_credential() -> None:
    with pytest.raises(ValueError, match="generated credential"):
        VpnClientCreationResult(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created"),
            client=VpnClient("alice", VpnProtocol.VLESS),
        )


def test_successful_awg_creation_retains_exact_config_snapshot() -> None:
    client = VpnClient("alice", VpnProtocol.AWG)
    config = VpnClientConfig(
        VpnProtocol.AWG,
        "alice",
        "alice.conf",
        "text/plain",
        VpnSecret(
            "[Interface]\n"
            "PrivateKey = client-private-key\n"
            "Address = 10.66.66.8/24\n"
            "Jc = 5\n"
            "Jmin = 10\n"
            "Jmax = 50\n"
            "S1 = 1\n"
            "S2 = 2\n"
            "S3 = 3\n"
            "S4 = 4\n"
            "H1 = 1\n"
            "H2 = 2\n"
            "H3 = 3\n"
            "H4 = 4\n"

            "[Peer]\n"
            "PublicKey = server-public-key\n"
            "Endpoint = example.invalid:51820\n"
            "AllowedIPs = 0.0.0.0/0, ::/0"
        ),
    )
    result = VpnClientCreationResult(
        VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created"),
        client=client,
        assigned_address="10.66.66.8",
        client_config=config,
    )
    assert result.client_config is config
    assert "Interface" not in repr(result)


def test_awg_creation_rejects_incomplete_client_config() -> None:
    config = VpnClientConfig(
        VpnProtocol.AWG,
        "alice",
        "alice.conf",
        "text/plain",
        VpnSecret("[Interface]\nPrivateKey = client-private-key"),
    )
    with pytest.raises(ValueError, match="one Interface and at least one Peer"):
        VpnClientCreationResult(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created"),
            client=VpnClient("alice", VpnProtocol.AWG),
            assigned_address="10.66.66.8",
            client_config=config,
        )


def test_awg_creation_rejects_missing_amnezia_parameters() -> None:
    config = VpnClientConfig(
        VpnProtocol.AWG,
        "alice",
        "alice.conf",
        "text/plain",
        VpnSecret(
            "[Interface]\nPrivateKey = client-private-key\n"
            "Address = 10.66.66.8/24\n[Peer]\n"
            "PublicKey = server-public-key\n"
            "Endpoint = example.invalid:51820\n"
            "AllowedIPs = 0.0.0.0/0"
        ),
    )
    with pytest.raises(ValueError, match="required AmneziaWG Interface fields"):
        VpnClientCreationResult(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created"),
            client=VpnClient("alice", VpnProtocol.AWG),
            assigned_address="10.66.66.8",
            client_config=config,
        )


def test_awg_creation_rejects_config_with_different_assigned_ip() -> None:
    config = VpnClientConfig(
        VpnProtocol.AWG,
        "alice",
        "alice.conf",
        "text/plain",
        VpnSecret(
            "[Interface]\nPrivateKey = client-private-key\n"
            "Address = 10.66.66.9/24\n"
            "Jc = 5\n"
            "Jmin = 10\n"
            "Jmax = 50\n"
            "S1 = 1\n"
            "S2 = 2\n"
            "S3 = 3\n"
            "S4 = 4\n"
            "H1 = 1\n"
            "H2 = 2\n"
            "H3 = 3\n"
            "H4 = 4\n"
            "[Peer]\n"
            "PublicKey = server-public-key\n"
            "Endpoint = example.invalid:51820\n"
            "AllowedIPs = 0.0.0.0/0"
        ),
    )
    with pytest.raises(ValueError, match="does not match assigned_address"):
        VpnClientCreationResult(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created"),
            client=VpnClient("alice", VpnProtocol.AWG),
            assigned_address="10.66.66.8",
            client_config=config,
        )


def test_awg_creation_config_snapshot_must_match_client_identity() -> None:
    config = VpnClientConfig(
        VpnProtocol.AWG,
        "bob",
        "alice.conf",
        "text/plain",
        VpnSecret(
            "[Interface]\n"
            "PrivateKey = client-private-key\n"
            "Address = 10.66.66.8/24\n"
            "Jc = 5\n"
            "Jmin = 10\n"
            "Jmax = 50\n"
            "S1 = 1\n"
            "S2 = 2\n"
            "S3 = 3\n"
            "S4 = 4\n"
            "H1 = 1\n"
            "H2 = 2\n"
            "H3 = 3\n"
            "H4 = 4\n"

            "[Peer]\n"
            "PublicKey = server-public-key\n"
            "Endpoint = example.invalid:51820\n"
            "AllowedIPs = 0.0.0.0/0, ::/0"
        ),
    )
    with pytest.raises(ValueError, match="belong to the created client"):
        VpnClientCreationResult(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created"),
            client=VpnClient("alice", VpnProtocol.AWG),
            assigned_address="10.66.66.8",
            client_config=config,
        )


def test_client_creation_separates_identity_and_credential() -> None:
    client = VpnClient("alice", VpnProtocol.HYSTERIA)
    link = VpnConnectionLink(
        VpnSecret(
            "hysteria2://alice%3Apassword-value@example.invalid:443/"
            "?obfs=salamander&obfs-password=shared-secret"
            "&sni=example.invalid&insecure=0"
        ),
        VpnProtocol.HYSTERIA,
        "alice",
        endpoint_port=443,
    )
    result = VpnClientCreationResult(
        VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created"),
        client=client,
        credential=VpnSecret("password-value"),
        connection_links=(link,),
    )
    assert result.client is client
    assert result.credential is not None
    assert "password-value" not in repr(result)


def test_successful_non_awg_creation_requires_connection_link_snapshot() -> None:
    with pytest.raises(ValueError, match="immutable connection-link snapshot"):
        VpnClientCreationResult(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created"),
            client=VpnClient("alice", VpnProtocol.VLESS),
            credential=VpnSecret("uuid"),
        )


def test_creation_link_must_match_created_client_and_credential() -> None:
    link = VpnConnectionLink(
        VpnSecret(
            "hysteria2://alice%3Aold-password@example.invalid:443/"
            "?obfs=salamander&obfs-password=shared-secret"
            "&sni=example.invalid&insecure=0"
        ),
        VpnProtocol.HYSTERIA,
        "alice",
        endpoint_port=443,
    )
    with pytest.raises(ValueError, match="creation credential"):
        VpnClientCreationResult(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created"),
            client=VpnClient("alice", VpnProtocol.HYSTERIA),
            credential=VpnSecret("new-password"),
            connection_links=(link,),
        )


def test_creation_links_must_be_an_ordered_sequence() -> None:
    with pytest.raises(TypeError, match="ordered sequence"):
        VpnClientCreationResult(
            VpnOperationResult(VpnOperationStatus.PARTIAL, "delivery pending"),
            client=VpnClient("alice", VpnProtocol.VLESS),
            credential=VpnSecret("uuid"),
            connection_links={"unordered"},
        )


def test_failed_client_creation_cannot_return_client_material() -> None:
    client = VpnClient("alice", VpnProtocol.VLESS)
    with pytest.raises(ValueError, match="failed creation"):
        VpnClientCreationResult(
            VpnOperationResult(VpnOperationStatus.FAILED, "failed"),
            client=client,
        )


def test_partial_creation_can_report_committed_client_without_delivery() -> None:
    client = VpnClient("alice", VpnProtocol.VLESS)
    result = VpnClientCreationResult(
        VpnOperationResult(
            VpnOperationStatus.PARTIAL,
            "client exists but Telegram delivery failed",
        ),
        client=client,
        credential=VpnSecret("generated-uuid"),
    )
    assert result.client is client
    assert result.credential is not None
    assert result.operation.success is False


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


def test_client_status_can_represent_authoritative_awg_presence_without_count() -> None:
    observed_at = datetime(2026, 12, 31, tzinfo=timezone.utc)
    status = VpnClientStatus(
        VpnClient("alice", VpnProtocol.AWG),
        online=True,
        observed_at=observed_at,
    )
    assert status.online is True
    assert status.active_devices is None


def test_active_device_count_is_hysteria_only() -> None:
    with pytest.raises(ValueError, match="only available from Hysteria"):
        VpnClientStatus(
            client=VpnClient("alice", VpnProtocol.AWG),
            online=True,
            active_devices=1,
            observed_at=datetime.now(timezone.utc),
        )


def test_client_status_preserves_device_count_and_last_activity() -> None:
    observed_at = datetime(2026, 12, 31, tzinfo=timezone.utc)
    status = VpnClientStatus(
        VpnClient("alice", VpnProtocol.HYSTERIA),
        online=True,
        active_devices=2,
        last_activity_at=observed_at,
        observed_at=observed_at,
    )
    assert status.active_devices == 2
    assert status.last_activity_at is observed_at


def test_client_status_requires_valid_counts_and_timezone_aware_timestamps() -> None:
    client = VpnClient("alice", VpnProtocol.VLESS)
    with pytest.raises(ValueError, match="active_devices"):
        VpnClientStatus(client, active_devices=-1)
    with pytest.raises(ValueError, match="timezone-aware"):
        VpnClientStatus(client, observed_at=datetime(2026, 12, 31))
    with pytest.raises(ValueError, match="timezone-aware"):
        VpnClientStatus(client, last_activity_at=datetime(2026, 12, 31))


def test_client_status_rejects_live_state_without_observation_time() -> None:
    client = VpnClient("alice", VpnProtocol.AWG)
    with pytest.raises(ValueError, match="observed_at"):
        VpnClientStatus(client, online=False)


def test_client_status_requires_authoritative_count_and_online_consistency() -> None:
    client = VpnClient("alice", VpnProtocol.HYSTERIA)
    observed_at = datetime(2026, 12, 31, tzinfo=timezone.utc)

    with pytest.raises(ValueError, match="authoritative online state"):
        VpnClientStatus(client, active_devices=1, observed_at=observed_at)
    with pytest.raises(ValueError, match="agree"):
        VpnClientStatus(
            client,
            online=False,
            active_devices=1,
            observed_at=observed_at,
        )
    with pytest.raises(ValueError, match="agree"):
        VpnClientStatus(
            client,
            online=True,
            active_devices=0,
            observed_at=observed_at,
        )


def test_traffic_counters_are_non_negative_integers() -> None:
    observed_at = datetime(2026, 12, 31, tzinfo=timezone.utc)
    assert VpnTrafficStats(upload_bytes=1, download_bytes=2, observed_at=observed_at)
    with pytest.raises(ValueError, match="upload_bytes"):
        VpnTrafficStats(upload_bytes=-1)
    with pytest.raises(TypeError, match="upload_bytes"):
        VpnTrafficStats(upload_bytes=True)
    with pytest.raises(TypeError, match="download_bytes"):
        VpnTrafficStats(download_bytes=1.5)


def test_measured_traffic_requires_observation_timestamp() -> None:
    with pytest.raises(ValueError, match="observed_at is required"):
        VpnTrafficStats(upload_bytes=1)


def test_traffic_timestamp_is_timezone_aware() -> None:
    observed_at = datetime(2026, 12, 31, tzinfo=timezone.utc)
    assert VpnTrafficStats(observed_at=observed_at).observed_at is observed_at


def test_traffic_counter_epoch_identifies_source_generation() -> None:
    stats = VpnTrafficStats(
        upload_bytes=10,
        counter_epoch="xray-start-123",
        observed_at=datetime(2026, 12, 31, tzinfo=timezone.utc),
    )
    assert stats.counter_epoch == "xray-start-123"
    with pytest.raises(ValueError, match="counter_epoch"):
        VpnTrafficStats(counter_epoch=" ")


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


def test_config_validation_service_accepts_native_non_mapping_config_types() -> None:
    class AwgConfigValidator:
        descriptor = VpnProtocolDescriptor(
            VpnProtocol.AWG,
            frozenset({VpnCapability.CONFIG_VALIDATE}),
        )

        def validate_config(self, config: str):
            return VpnConfigValidation(bool(config))

    assert isinstance(AwgConfigValidator(), VpnConfigValidationService)


def test_connection_link_redacts_uri_from_repr() -> None:
    link = VpnConnectionLink(
        VpnSecret(
            "vless://123e4567-e89b-12d3-a456-426614174000@example.invalid:443"
            "?encryption=none&security=reality&type=tcp&sni=example.invalid"
            "&fp=chrome&pbk=public-key&sid=short-id"
        ),
        VpnProtocol.VLESS,
        "alice",
        endpoint_port=443,
    )
    assert link.uri.reveal().startswith("vless://")
    assert "secret" not in repr(link)


def test_vless_link_requires_uuid_only_userinfo() -> None:
    with pytest.raises(ValueError, match="valid UUID"):
        VpnConnectionLink(
            VpnSecret(
                "vless://not-a-uuid@example.invalid:443?encryption=none"
                "&security=reality&type=tcp&sni=example.invalid&fp=chrome"
                "&pbk=public-key&sid=short-id"
            ),
            VpnProtocol.VLESS,
            "alice",
            endpoint_port=443,
        )
    with pytest.raises(ValueError, match="only its UUID"):
        VpnConnectionLink(
            VpnSecret(
                "vless://123e4567-e89b-12d3-a456-426614174000:extra"
                "@example.invalid:443?encryption=none&security=reality&type=tcp"
                "&sni=example.invalid&fp=chrome&pbk=public-key&sid=short-id"
            ),
            VpnProtocol.VLESS,
            "alice",
            endpoint_port=443,
        )


def test_vless_link_requires_complete_reality_parameters() -> None:
    with pytest.raises(ValueError, match="native Reality transport"):
        VpnConnectionLink(
            VpnSecret(
                "vless://123e4567-e89b-12d3-a456-426614174000@example.invalid:443"
                "?security=reality"
            ),
            VpnProtocol.VLESS,
            "alice",
            endpoint_port=443,
        )
    with pytest.raises(ValueError, match="one non-empty SNI"):
        VpnConnectionLink(
            VpnSecret(
                "vless://123e4567-e89b-12d3-a456-426614174000@example.invalid:443"
                "?encryption=none&security=reality"
                "&type=tcp&fp=chrome&pbk=public-key&sid=short-id"
            ),
            VpnProtocol.VLESS,
            "alice",
            endpoint_port=443,
        )


def test_vless_link_rejects_duplicate_reality_parameters() -> None:
    with pytest.raises(ValueError, match="one non-empty SNI"):
        VpnConnectionLink(
            VpnSecret(
                "vless://123e4567-e89b-12d3-a456-426614174000@example.invalid:443"
                "?encryption=none&security=reality"
                "&type=tcp&sni=one.example&sni=two.example&fp=chrome"
                "&pbk=public-key&sid=short-id"
            ),
            VpnProtocol.VLESS,
            "alice",
            endpoint_port=443,
        )


def test_connection_link_preserves_port_and_ui_label_metadata() -> None:
    link = VpnConnectionLink(
        VpnSecret(
            "vless://123e4567-e89b-12d3-a456-426614174000@example.invalid:443"
            "?encryption=none&security=reality&type=tcp&sni=example.invalid"
            "&fp=chrome&pbk=public-key&sid=short-id"
        ),
        VpnProtocol.VLESS,
        "alice",
        endpoint_port=443,
        label="VLESS 443",
    )
    assert link.endpoint_port == 443
    assert link.label == "VLESS 443"

    with pytest.raises(ValueError, match="endpoint_port"):
        VpnConnectionLink(
            VpnSecret("vless://secret@example.invalid:70000"),
            VpnProtocol.VLESS,
            "alice",
            endpoint_port=70000,
        )

    with pytest.raises(ValueError, match="does not match"):
        VpnConnectionLink(
            VpnSecret(
                "vless://123e4567-e89b-12d3-a456-426614174000@example.invalid:443"
                "?encryption=none&security=reality&type=tcp&sni=example.invalid"
                "&fp=chrome&pbk=public-key&sid=short-id"
            ),
            VpnProtocol.VLESS,
            "alice",
            endpoint_port=2096,
        )

    with pytest.raises(ValueError, match="scheme"):
        VpnConnectionLink(
            VpnSecret(
                "vless://123e4567-e89b-12d3-a456-426614174000@example.invalid:443"
                "?encryption=none&security=reality&type=tcp&sni=example.invalid"
                "&fp=chrome&pbk=public-key&sid=short-id"
            ),
            VpnProtocol.HYSTERIA,
            "alice",
            endpoint_port=443,
        )

    with pytest.raises(ValueError, match="AWG uses"):
        VpnConnectionLink(
            VpnSecret("awg://secret@example.invalid:443"),
            VpnProtocol.AWG,
            "alice",
            endpoint_port=443,
        )


def test_connection_link_requires_password_for_password_based_protocols() -> None:
    for protocol, uri in (
        (VpnProtocol.HYSTERIA, "hysteria2://alice@example.invalid:443"),
        (VpnProtocol.NAIVEPROXY, "naive+https://alice@example.invalid:443"),
    ):
        with pytest.raises(ValueError, match="non-empty password"):
            VpnConnectionLink(
                VpnSecret(uri),
                protocol,
                "alice",
                endpoint_port=443,
            )


def test_hysteria_link_requires_server_obfuscation_and_tls_parameters() -> None:
    with pytest.raises(ValueError, match="Salamander, SNI and TLS verification"):
        VpnConnectionLink(
            VpnSecret(
                "hysteria2://alice%3Asecret@example.invalid:443"
            ),
            VpnProtocol.HYSTERIA,
            "alice",
            endpoint_port=443,
        )


def test_hysteria_link_accepts_native_encoded_auth_format() -> None:
    link = VpnConnectionLink(
        VpnSecret(
            "hysteria2://alice%3Asecret@example.invalid:443/"
            "?obfs=salamander&obfs-password=shared-secret"
            "&sni=example.invalid&insecure=0"
        ),
        VpnProtocol.HYSTERIA,
        "alice",
        endpoint_port=443,
    )
    assert link.protocol is VpnProtocol.HYSTERIA


def test_hysteria_link_rejects_duplicate_required_query_parameters() -> None:
    for query in (
        "obfs=salamander&obfs-password=one&obfs-password=two"
        "&sni=example.invalid&insecure=0",
        "obfs=salamander&obfs-password=shared-secret"
        "&sni=one.example&sni=two.example&insecure=0",
    ):
        with pytest.raises(ValueError, match="Salamander, SNI"):
            VpnConnectionLink(
                VpnSecret(
                    "hysteria2://alice%3Asecret@example.invalid:443/?" + query
                ),
                VpnProtocol.HYSTERIA,
                "alice",
                endpoint_port=443,
            )


def test_password_based_connection_link_must_match_client_identity() -> None:
    for protocol, uri in (
        (
            VpnProtocol.HYSTERIA,
            "hysteria2://bob%3Asecret@example.invalid:443/"
            "?obfs=salamander&obfs-password=shared-secret"
            "&sni=example.invalid&insecure=0",
        ),
        (
            VpnProtocol.NAIVEPROXY,
            "naive+https://bob:secret@example.invalid:443",
        ),
    ):
        with pytest.raises(ValueError, match="does not match link identity"):
            VpnConnectionLink(
                VpnSecret(uri),
                protocol,
                "alice",
                endpoint_port=443,
            )


def test_password_based_connection_link_accepts_percent_encoded_identity() -> None:
    link = VpnConnectionLink(
        VpnSecret(
            "hysteria2://%61lice%3Asecret@example.invalid:443/"
            "?obfs=salamander&obfs-password=shared-secret"
            "&sni=example.invalid&insecure=0"
        ),
        VpnProtocol.HYSTERIA,
        "alice",
        endpoint_port=443,
    )
    assert link.username == "alice"


def test_partial_creation_requires_client_identity_for_reconciliation() -> None:
    with pytest.raises(ValueError, match="identify the client"):
        VpnClientCreationResult(
            VpnOperationResult(VpnOperationStatus.PARTIAL, "mutation uncertain"),
        )


def test_partial_awg_creation_requires_valid_address_for_reconciliation() -> None:
    operation = VpnOperationResult(
        VpnOperationStatus.RECOVERY_REQUIRED,
        "AWG runtime peer rollback failed",
        reconciliation_id="awg-recovery-123",
    )
    client = VpnClient("alice", VpnProtocol.AWG)

    with pytest.raises(ValueError, match="assigned_address"):
        VpnClientCreationResult(operation, client=client)
    with pytest.raises(ValueError, match="valid IP address"):
        VpnClientCreationResult(
            operation,
            client=client,
            assigned_address="not-an-ip",
        )

    result = VpnClientCreationResult(
        operation,
        client=client,
        assigned_address="10.66.66.8",
    )
    assert result.assigned_address == "10.66.66.8"


def test_partial_creation_rejects_invalid_client_identity_type() -> None:
    with pytest.raises(TypeError, match="client"):
        VpnClientCreationResult(
            VpnOperationResult(VpnOperationStatus.PARTIAL, "partially created"),
            client="alice",
        )


def test_connection_link_service_supports_multiple_inbounds() -> None:
    class MultiLinkAdapter:
        def get_connection_links(self, username: str):
            return (
                VpnConnectionLink(
                    VpnSecret(
                        "vless://123e4567-e89b-12d3-a456-426614174001@"
                        "example.invalid:443?encryption=none&security=reality"
                        "&type=tcp&sni=example.invalid&fp=chrome"
                        "&pbk=public-key&sid=short-id"
                    ),
                    VpnProtocol.VLESS,
                    username,
                    endpoint_port=443,
                ),
                VpnConnectionLink(
                    VpnSecret(
                        "vless://123e4567-e89b-12d3-a456-426614174002@"
                        "example.invalid:8443?encryption=none&security=reality"
                        "&type=tcp&sni=example.invalid&fp=chrome"
                        "&pbk=public-key&sid=short-id"
                    ),
                    VpnProtocol.VLESS,
                    username,
                    endpoint_port=8443,
                ),
            )

    adapter = MultiLinkAdapter()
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

    with pytest.raises(ValueError, match="safe basename"):
        VpnClientConfig(
            VpnProtocol.AWG,
            "alice",
            "../alice.conf",
            "text/plain",
            VpnSecret("private config"),
        )


def test_rotation_success_requires_fresh_delivery_material() -> None:
    client = VpnClient("alice", VpnProtocol.HYSTERIA)
    link = VpnConnectionLink(
        VpnSecret(
            "hysteria2://alice%3Anew-password@example.invalid:443/"
            "?obfs=salamander&obfs-password=shared-secret"
            "&sni=example.invalid&insecure=0"
        ),
        VpnProtocol.HYSTERIA,
        "alice",
        endpoint_port=443,
    )
    result = VpnCredentialRotationResult(
        VpnOperationResult(VpnOperationStatus.SUCCEEDED, "rotated"),
        client=client,
        connection_links=(link,),
    )
    assert result.operation.success is True
    assert len(result.connection_links) == 1
    assert "new-password" not in repr(result)


def test_rotation_rejects_link_with_different_rotated_credential() -> None:
    link = VpnConnectionLink(
        VpnSecret(
            "hysteria2://alice%3Aold-password@example.invalid:443/"
            "?obfs=salamander&obfs-password=shared-secret"
            "&sni=example.invalid&insecure=0"
        ),
        VpnProtocol.HYSTERIA,
        "alice",
        endpoint_port=443,
    )
    with pytest.raises(ValueError, match="does not match rotation credential"):
        VpnCredentialRotationResult(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "rotated"),
            client=VpnClient("alice", VpnProtocol.HYSTERIA),
            credential=VpnSecret("new-password"),
            connection_links=(link,),
        )


def test_naiveproxy_rotation_rejects_link_with_old_password() -> None:
    link = VpnConnectionLink(
        VpnSecret(
            "naive+https://alice:old-password@example.invalid:443?padding=true"
        ),
        VpnProtocol.NAIVEPROXY,
        "alice",
        endpoint_port=443,
    )
    with pytest.raises(ValueError, match="does not match rotation credential"):
        VpnCredentialRotationResult(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "rotated"),
            client=VpnClient("alice", VpnProtocol.NAIVEPROXY),
            credential=VpnSecret("new-password"),
            connection_links=(link,),
        )


def test_vless_rotation_rejects_link_with_old_uuid() -> None:
    link = VpnConnectionLink(
        VpnSecret(
            "vless://123e4567-e89b-12d3-a456-426614174003@example.invalid:443"
            "?encryption=none&security=reality&type=tcp&sni=example.invalid"
            "&fp=chrome&pbk=public-key&sid=short-id"
        ),
        VpnProtocol.VLESS,
        "alice",
        endpoint_port=443,
    )
    with pytest.raises(ValueError, match="does not match rotation credential"):
        VpnCredentialRotationResult(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "rotated"),
            client=VpnClient("alice", VpnProtocol.VLESS),
            credential=VpnSecret("new-uuid"),
            connection_links=(link,),
        )


def test_rotation_accepts_matching_credential_and_connection_link() -> None:
    link = VpnConnectionLink(
        VpnSecret(
            "hysteria2://alice%3Anew-password@example.invalid:443/"
            "?obfs=salamander&obfs-password=shared-secret"
            "&sni=example.invalid&insecure=0"
        ),
        VpnProtocol.HYSTERIA,
        "alice",
        endpoint_port=443,
    )
    result = VpnCredentialRotationResult(
        VpnOperationResult(VpnOperationStatus.SUCCEEDED, "rotated"),
        client=VpnClient("alice", VpnProtocol.HYSTERIA),
        credential=VpnSecret("new-password"),
        connection_links=(link,),
    )
    assert result.operation.status is VpnOperationStatus.SUCCEEDED


def test_rotation_cannot_claim_success_without_fresh_connection_link() -> None:
    with pytest.raises(ValueError, match="fresh connection-link snapshot"):
        VpnCredentialRotationResult(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "rotated"),
            client=VpnClient("alice", VpnProtocol.HYSTERIA),
        )


def test_rotation_links_must_be_an_ordered_sequence() -> None:
    with pytest.raises(TypeError, match="ordered sequence"):
        VpnCredentialRotationResult(
            VpnOperationResult(VpnOperationStatus.PARTIAL, "delivery pending"),
            client=VpnClient("alice", VpnProtocol.HYSTERIA),
            credential=VpnSecret("new-password"),
            connection_links={"unordered"},
        )


def test_partial_rotation_requires_client_identity_for_reconciliation() -> None:
    with pytest.raises(ValueError, match="identify the client"):
        VpnCredentialRotationResult(
            VpnOperationResult(VpnOperationStatus.PARTIAL, "rotation uncertain"),
        )


def test_partial_rotation_without_new_material_requires_recovery() -> None:
    with pytest.raises(ValueError, match="partial rotation must retain"):
        VpnCredentialRotationResult(
            VpnOperationResult(VpnOperationStatus.PARTIAL, "password changed"),
            client=VpnClient("alice", VpnProtocol.HYSTERIA),
        )


def test_rotation_can_report_committed_but_undeliverable_credentials() -> None:
    client = VpnClient("alice", VpnProtocol.HYSTERIA)
    result = VpnCredentialRotationResult(
        VpnOperationResult(
            VpnOperationStatus.PARTIAL,
            "password changed but Telegram delivery failed",
        ),
        client=client,
        credential=VpnSecret("new-password"),
    )
    assert result.operation.status is VpnOperationStatus.PARTIAL


def test_descriptor_is_immutable_and_normalizes_capabilities() -> None:
    descriptor = VpnProtocolDescriptor(
        VpnProtocol.NAIVEPROXY,
        {VpnCapability.CLIENT_CREATE},
    )
    assert descriptor.supports(VpnCapability.CLIENT_CREATE)
    with pytest.raises(FrozenInstanceError):
        descriptor.protocol = VpnProtocol.AWG


def test_client_protocol_does_not_force_optional_telemetry() -> None:
    class MinimalClientAdapter:
        descriptor = VpnProtocolDescriptor(
            VpnProtocol.AWG,
            frozenset({VpnCapability.CLIENT_LIST, VpnCapability.CLIENT_CREATE}),
        )

        def list_clients(self):
            return ()

        def create_client(self, username):
            return VpnClientCreationResult(
                VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created"),
                client=VpnClient(username, VpnProtocol.AWG),
                assigned_address="10.66.66.8",
                client_config=VpnClientConfig(
                    VpnProtocol.AWG,
                    username,
                    f"{username}.conf",
                    "text/plain",
                    VpnSecret(
                        "[Interface]\n"
                        "PrivateKey = client-private-key\n"
                        "Address = 10.66.66.8/24\n"
            "Jc = 5\n"
            "Jmin = 10\n"
            "Jmax = 50\n"
            "S1 = 1\n"
            "S2 = 2\n"
            "S3 = 3\n"
            "S4 = 4\n"
            "H1 = 1\n"
            "H2 = 2\n"
            "H3 = 3\n"
            "H4 = 4\n"

                        "[Peer]\n"
                        "PublicKey = server-public-key\n"
                        "Endpoint = example.invalid:51820\n"
                        "AllowedIPs = 0.0.0.0/0, ::/0"
                    ),
                ),
            )

    adapter = MinimalClientAdapter()
    assert isinstance(adapter, VpnClientService)
    assert not isinstance(adapter, VpnTrafficStatsService)


def test_client_service_does_not_expose_delete_or_rename_bypassing_coordinator(
) -> None:
    class MinimalClientAdapter:
        descriptor = VpnProtocolDescriptor(
            VpnProtocol.AWG,
            frozenset({VpnCapability.CLIENT_LIST, VpnCapability.CLIENT_CREATE}),
        )

        def list_clients(self):
            return ()

        def create_client(self, username):
            return VpnClientCreationResult(
                VpnOperationResult(VpnOperationStatus.SUCCEEDED, "created"),
                client=VpnClient(username, VpnProtocol.AWG),
                assigned_address="10.66.66.8",
            )

    adapter = MinimalClientAdapter()
    assert isinstance(adapter, VpnClientService)
    assert not hasattr(adapter, "delete_client")
    assert not hasattr(adapter, "rename_client")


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


def test_capability_check_rejects_invalid_arguments() -> None:
    descriptor = VpnProtocolDescriptor(VpnProtocol.AWG, frozenset())
    with pytest.raises(TypeError, match="descriptor"):
        ensure_capability(object(), VpnCapability.TRAFFIC_STATS)
    with pytest.raises(TypeError, match="capability"):
        ensure_capability(descriptor, "traffic_stats")



def test_client_list_and_provision_contracts_can_be_migrated_independently() -> None:
    class ReadOnlyAdapter:
        descriptor = VpnProtocolDescriptor(
            VpnProtocol.VLESS,
            frozenset({VpnCapability.CLIENT_LIST}),
        )

        def list_clients(self):
            return (VpnClient("alice", VpnProtocol.VLESS),)

    class ProvisionOnlyAdapter:
        descriptor = VpnProtocolDescriptor(
            VpnProtocol.HYSTERIA,
            frozenset({VpnCapability.CLIENT_CREATE}),
        )

        def create_client(self, username):
            return VpnClientCreationResult(
                VpnOperationResult(VpnOperationStatus.FAILED, "not provisioned"),
            )

    reader = ReadOnlyAdapter()
    provisioner = ProvisionOnlyAdapter()

    assert isinstance(reader, VpnClientListService)
    assert not isinstance(reader, VpnClientProvisionService)
    assert not isinstance(reader, VpnClientService)
    assert isinstance(provisioner, VpnClientProvisionService)
    assert not isinstance(provisioner, VpnClientListService)
    assert not isinstance(provisioner, VpnClientService)



def test_partial_awg_creation_requires_immutable_config_snapshot() -> None:
    with pytest.raises(ValueError, match="committed AWG creation"):
        VpnClientCreationResult(
            VpnOperationResult(
                VpnOperationStatus.PARTIAL,
                "AWG client committed but config export failed",
            ),
            client=VpnClient("alice", VpnProtocol.AWG),
            assigned_address="10.66.66.8",
        )

def test_awg_recovery_result_allows_unknown_address_when_journal_is_unreadable() -> None:
    result = VpnClientCreationResult(
        VpnOperationResult(
            VpnOperationStatus.RECOVERY_REQUIRED,
            "journal could not be read",
            reconciliation_id="a" * 32,
        ),
        client=VpnClient("alice", VpnProtocol.AWG),
    )

    assert result.assigned_address is None
    assert result.operation.reconciliation_id == "a" * 32
