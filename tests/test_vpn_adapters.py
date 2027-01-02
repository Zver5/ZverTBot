"""Tests for VPN list, provisioning and credential-rotation adapters."""

from __future__ import annotations

import threading
from unittest.mock import Mock

import pytest

import services.vpn_adapters as adapters
from services.native_mutation import NativeMutationData
from services.vpn_contracts import VpnProtocol


def test_vless_adapter_returns_deterministic_client_identity_snapshot(monkeypatch):
    monkeypatch.setattr(adapters, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(
        adapters,
        "get_vless_inbounds",
        lambda _config: [
            {
                "protocol": "vless",
                "port": 443,
                "settings": {
                    "clients": [
                        {"email": "Zed", "id": "00000000-0000-0000-0000-000000000003"},
                        {
                            "email": "alice",
                            "id": "00000000-0000-0000-0000-000000000001",
                        },
                    ]
                },
            },
            {
                "protocol": "vless",
                "port": 2096,
                "settings": {
                    "clients": [
                        {"email": "Zed", "id": "00000000-0000-0000-0000-000000000003"},
                        {"email": "Bob", "id": "00000000-0000-0000-0000-000000000002"},
                    ]
                },
            },
        ],
    )

    clients = adapters.get_vpn_client_list_service(VpnProtocol.VLESS).list_clients()

    assert [(client.username, client.protocol) for client in clients] == [
        ("alice", VpnProtocol.VLESS),
        ("Bob", VpnProtocol.VLESS),
        ("Zed", VpnProtocol.VLESS),
    ]


def test_awg_adapter_reads_registry_and_rejects_casefold_duplicates(monkeypatch):
    monkeypatch.setattr(
        adapters,
        "load_awg_registry",
        lambda: {
            "Alice": {"pubkey": "public-key-1"},
            "alice": {"pubkey": "public-key-2"},
        },
    )

    with pytest.raises(ValueError, match="ambiguous client identities"):
        adapters.get_vpn_client_list_service(VpnProtocol.AWG).list_clients()


def test_awg_adapter_returns_stable_client_order(monkeypatch):
    monkeypatch.setattr(
        adapters,
        "load_awg_registry",
        lambda: {
            "zeta": {"pubkey": "public-key-z"},
            "Alpha": {"pubkey": "public-key-a"},
            "beta": {"pubkey": "public-key-b"},
        },
    )

    clients = adapters.get_vpn_client_list_service("awg").list_clients()

    assert [client.username for client in clients] == ["Alpha", "beta", "zeta"]


@pytest.mark.parametrize(
    ("protocol", "loader_name"),
    [
        (VpnProtocol.VLESS, "load_xray_config"),
        (VpnProtocol.HYSTERIA, "load_hysteria_config"),
        (VpnProtocol.NAIVEPROXY, "load_naive_config"),
    ],
)
def test_missing_optional_protocol_config_preserves_empty_list_behavior(
    monkeypatch,
    protocol,
    loader_name,
):
    def missing():
        raise FileNotFoundError("configuration is not installed")

    monkeypatch.setattr(adapters, loader_name, missing)

    assert adapters.get_vpn_client_list_service(protocol).list_clients() == ()


def test_naiveproxy_adapter_rejects_malformed_users_section(monkeypatch):
    monkeypatch.setattr(adapters, "load_naive_config", lambda: {"users": []})

    with pytest.raises(ValueError, match="invalid users section"):
        adapters.get_vpn_client_list_service(VpnProtocol.NAIVEPROXY).list_clients()


def test_unknown_protocol_has_explicit_resolution_error():
    with pytest.raises(ValueError, match="Unknown VPN client protocol"):
        adapters.get_vpn_client_list_service("unknown")


def test_adapter_descriptors_advertise_supported_create_and_rotation_capabilities():
    for protocol in VpnProtocol:
        adapter = adapters.get_vpn_client_list_service(protocol)
        assert adapter.descriptor.protocol is protocol
        assert adapter.descriptor.supports(adapters.VpnCapability.CLIENT_LIST)
        assert adapter.descriptor.supports(adapters.VpnCapability.CLIENT_CREATE)
        assert (
            adapter.descriptor.supports(adapters.VpnCapability.CREDENTIAL_ROTATE)
            is (
                protocol is VpnProtocol.HYSTERIA
            )
        )



@pytest.mark.parametrize(
    ("names", "message"),
    [
        (
            [
                {"email": "alice", "id": "00000000-0000-0000-0000-000000000001"},
                {"email": "alice", "id": "00000000-0000-0000-0000-000000000002"},
            ],
            "maps to multiple UUIDs",
        ),
        (
            [
                {"email": "alice", "id": "00000000-0000-0000-0000-000000000001"},
                {"email": "bob", "id": "00000000-0000-0000-0000-000000000001"},
            ],
            "conflicting usernames",
        ),
    ],
)
def test_vless_adapter_rejects_conflicting_native_identity(monkeypatch, names, message):
    monkeypatch.setattr(adapters, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(
        adapters,
        "get_vless_inbounds",
        lambda _config: [{"settings": {"clients": names}}],
    )

    with pytest.raises(ValueError, match=message):
        adapters.get_vpn_client_list_service(VpnProtocol.VLESS).list_clients()


def test_vless_adapter_rejects_invalid_native_uuid(monkeypatch):
    monkeypatch.setattr(adapters, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(
        adapters,
        "get_vless_inbounds",
        lambda _config: [
            {"settings": {"clients": [{"email": "alice", "id": "not-a-uuid"}]}}
        ],
    )

    with pytest.raises(ValueError, match="invalid UUID"):
        adapters.get_vpn_client_list_service(VpnProtocol.VLESS).list_clients()


def test_awg_adapter_rejects_duplicate_native_public_key(monkeypatch):
    monkeypatch.setattr(
        adapters,
        "load_awg_registry",
        lambda: {
            "alice": {"pubkey": "same-public-key"},
            "bob": {"pubkey": "same-public-key"},
        },
    )

    with pytest.raises(ValueError, match="PublicKey is assigned to multiple clients"):
        adapters.get_vpn_client_list_service(VpnProtocol.AWG).list_clients()



def test_hysteria_adapter_returns_protocol_clients(monkeypatch):
    monkeypatch.setattr(adapters, "load_hysteria_config", lambda: {"auth": {}})
    monkeypatch.setattr(
        adapters,
        "get_hysteria_users",
        lambda _config: {"zeta": "password-z", "Alice": "password-a"},
    )

    clients = adapters.get_vpn_client_list_service(VpnProtocol.HYSTERIA).list_clients()

    assert [client.username for client in clients] == ["Alice", "zeta"]


def test_naiveproxy_adapter_returns_protocol_clients(monkeypatch):
    monkeypatch.setattr(
        adapters,
        "load_naive_config",
        lambda: {"users": {"zeta": "password-z", "Alice": "password-a"}},
    )

    clients = adapters.get_vpn_client_list_service(
        VpnProtocol.NAIVEPROXY
    ).list_clients()

    assert [client.username for client in clients] == ["Alice", "zeta"]



def test_vless_adapter_ignores_non_user_rows_without_email(monkeypatch):
    monkeypatch.setattr(adapters, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(
        adapters,
        "get_vless_inbounds",
        lambda _config: [
            {
                "settings": {
                    "clients": [
                        {"id": "00000000-0000-0000-0000-000000000001"},
                        None,
                        {
                            "email": "alice",
                            "id": "00000000-0000-0000-0000-000000000002",
                        },
                    ]
                }
            }
        ],
    )

    clients = adapters.get_vpn_client_list_service(VpnProtocol.VLESS).list_clients()

    assert [client.username for client in clients] == ["alice"]



def test_vless_provision_adapter_returns_credential_and_immutable_link(monkeypatch):
    from services.native_mutation import NativeMutationResult, NativeMutationState
    from services.vpn_contracts import VpnOperationStatus

    uuid = "123e4567-e89b-12d3-a456-426614174000"
    monkeypatch.setattr(
        adapters,
        "xray_add_user",
        lambda _username: NativeMutationResult(
            True,
            "Xray client created",
            NativeMutationState.COMMITTED,
            data=NativeMutationData(credential=uuid),
        ),
    )
    monkeypatch.setattr(
        adapters,
        "xray_get_link",
        lambda _username: (
            f"vless://{uuid}@example.invalid:443"
            "?encryption=none&security=reality&type=tcp"
            "&sni=example.invalid&fp=chrome&pbk=public-key&sid=short-id#alice"
        ),
    )
    monkeypatch.setattr(adapters, "xray_get_ports", lambda _username: [443])

    result = adapters.get_vpn_client_provision_service("vless").create_client("alice")

    assert result.operation.status is VpnOperationStatus.SUCCEEDED
    assert result.credential.reveal() == uuid
    assert len(result.connection_links) == 1
    assert "123e4567" not in repr(result)
    assert result.connection_links[0].endpoint_port == 443
    assert result.connection_links[0].label == "MTS/Мегафон/Tele2"


def test_vless_provision_adapter_preserves_configured_inbound_label_order(
    monkeypatch,
):
    from services.native_mutation import NativeMutationResult, NativeMutationState
    from services.vpn_contracts import VpnOperationStatus

    uuid = "123e4567-e89b-12d3-a456-426614174000"
    link_template = (
        f"vless://{uuid}@example.invalid:PORT"
        "?encryption=none&security=reality&type=tcp"
        "&sni=example.invalid&fp=chrome&pbk=public-key&sid=short-id#alice"
    )
    monkeypatch.setattr(
        adapters,
        "xray_add_user",
        lambda _username: NativeMutationResult(
            True,
            "Xray client created",
            NativeMutationState.COMMITTED,
            data=NativeMutationData(credential=uuid),
        ),
    )
    # The legacy UI labels are tied to inbound order, not hard-coded ports.
    monkeypatch.setattr(
        adapters,
        "xray_get_link",
        lambda _username: "\n".join(
            link_template.replace("PORT", str(port))
            for port in (2096, 443)
        ),
    )
    monkeypatch.setattr(adapters, "xray_get_ports", lambda _username: [2096, 443])

    result = adapters.get_vpn_client_provision_service("vless").create_client("alice")

    assert result.operation.status is VpnOperationStatus.SUCCEEDED
    assert [link.endpoint_port for link in result.connection_links] == [2096, 443]
    assert [link.label for link in result.connection_links] == [
        "MTS/Мегафон/Tele2",
        "Билайн",
    ]



def test_vless_provision_adapter_reports_partial_when_link_snapshot_fails(
    monkeypatch,
):
    from services.native_mutation import NativeMutationResult, NativeMutationState
    from services.vpn_contracts import VpnOperationStatus

    uuid = "123e4567-e89b-12d3-a456-426614174000"
    monkeypatch.setattr(
        adapters,
        "xray_add_user",
        lambda _username: NativeMutationResult(
            True,
            "Xray client created",
            NativeMutationState.COMMITTED,
            data=NativeMutationData(credential=uuid),
        ),
    )
    monkeypatch.setattr(adapters, "xray_get_link", lambda _username: "")
    monkeypatch.setattr(adapters, "xray_get_ports", lambda _username: [443])

    result = adapters.get_vpn_client_provision_service("vless").create_client("alice")

    assert result.operation.status is VpnOperationStatus.PARTIAL
    assert result.client.username == "alice"
    assert result.credential.reveal() == uuid
    assert result.connection_links == ()


def test_vless_provision_adapter_rejects_incomplete_multi_inbound_snapshot(
    monkeypatch,
):
    from services.native_mutation import NativeMutationResult, NativeMutationState
    from services.vpn_contracts import VpnOperationStatus

    uuid = "123e4567-e89b-12d3-a456-426614174000"
    monkeypatch.setattr(
        adapters,
        "xray_add_user",
        lambda _username: NativeMutationResult(
            True,
            "Xray client created",
            NativeMutationState.COMMITTED,
            data=NativeMutationData(credential=uuid),
        ),
    )
    monkeypatch.setattr(
        adapters,
        "xray_get_link",
        lambda _username: (
            f"vless://{uuid}@example.invalid:443"
            "?encryption=none&security=reality&type=tcp"
            "&sni=example.invalid&fp=chrome&pbk=public-key&sid=short-id#alice"
        ),
    )
    monkeypatch.setattr(
        adapters,
        "xray_get_ports",
        lambda _username: [443, 2096],
    )

    result = adapters.get_vpn_client_provision_service("vless").create_client("alice")

    assert result.operation.status is VpnOperationStatus.PARTIAL
    assert result.credential.reveal() == uuid
    assert result.connection_links == ()



def test_hysteria_create_and_rotation_use_fresh_credential_links(monkeypatch):
    from services.native_mutation import NativeMutationResult, NativeMutationState
    from services.vpn_contracts import VpnOperationStatus

    password = "new-password"
    uri = (
        "hysteria2://alice%3Anew-password@example.invalid:443/"
        "?obfs=salamander&obfs-password=shared-secret"
        "&sni=example.invalid&insecure=0#alice"
    )
    monkeypatch.setattr(
        adapters,
        "hysteria_add_user",
        lambda _username: NativeMutationResult(
            True,
            "Hysteria client created",
            NativeMutationState.COMMITTED,
            data=NativeMutationData(credential=password),
        ),
    )
    monkeypatch.setattr(adapters, "hysteria_rotate_credentials", lambda _username: (
        NativeMutationResult(
            True,
            "Hysteria credentials rotated",
            NativeMutationState.COMMITTED,
            data=NativeMutationData(credential=password),
        )
    ))
    generated_passwords = []

    def get_link(_username, *, password):
        generated_passwords.append(password)
        return uri

    monkeypatch.setattr(adapters, "hysteria_get_link", get_link)

    adapter = adapters.get_vpn_client_provision_service("hysteria")
    created = adapter.create_client("alice")
    rotation_service = adapters.get_vpn_credential_rotation_service("hysteria")
    rotated = rotation_service.rotate_credentials("alice")

    assert created.operation.status is VpnOperationStatus.SUCCEEDED
    assert created.credential.reveal() == password
    assert created.connection_links[0].uri.reveal() == uri
    assert rotated.operation.status is VpnOperationStatus.SUCCEEDED
    assert rotated.credential.reveal() == password
    assert rotated.connection_links[0].uri.reveal() == uri
    assert generated_passwords == [password, password]


def test_hysteria_rotation_serializes_mutation_and_link_snapshot(monkeypatch):
    from services.native_mutation import NativeMutationResult, NativeMutationState

    first_link_entered = threading.Event()
    release_first_link = threading.Event()
    second_attempted = threading.Event()
    second_rotation_entered = threading.Event()
    state = {"password": None, "rotate_calls": 0}
    results = {}
    errors = []

    def rotate(_username):
        state["rotate_calls"] += 1
        password = f"password-{state['rotate_calls']}"
        state["password"] = password
        if state["rotate_calls"] == 2:
            second_rotation_entered.set()
        return NativeMutationResult(
            True,
            "Hysteria credentials rotated",
            NativeMutationState.COMMITTED,
            data=NativeMutationData(credential=password),
        )

    def get_link(_username, *, password):
        assert state["password"] == password
        if password == "password-1":
            first_link_entered.set()
            if not release_first_link.wait(timeout=5):
                raise TimeoutError("first link snapshot was not released")
        return (
            f"hysteria2://alice%3A{password}@example.invalid:443/"
            "?obfs=salamander&obfs-password=shared-secret"
            "&sni=example.invalid&insecure=0#alice"
        )

    monkeypatch.setattr(adapters, "hysteria_rotate_credentials", rotate)
    monkeypatch.setattr(adapters, "hysteria_get_link", get_link)
    service = adapters.get_vpn_credential_rotation_service("hysteria")

    def run_rotation(key, before_call=None):
        try:
            if before_call is not None:
                before_call.set()
            results[key] = service.rotate_credentials("alice")
        except Exception as exc:
            errors.append(exc)

    first = threading.Thread(target=run_rotation, args=("first",))
    second = threading.Thread(
        target=run_rotation,
        args=("second", second_attempted),
    )
    first.start()
    assert first_link_entered.wait(timeout=5)
    second.start()
    assert second_attempted.wait(timeout=5)

    # The first adapter call still owns the shared client-operation lock while
    # it builds its immutable link snapshot. The second native rotation cannot
    # change the password underneath that snapshot.
    assert not second_rotation_entered.wait(timeout=0.5)
    release_first_link.set()
    first.join(timeout=5)
    second.join(timeout=5)

    assert not first.is_alive()
    assert not second.is_alive()
    assert errors == []
    assert state["rotate_calls"] == 2
    assert results["first"].credential.reveal() == "password-1"
    assert results["first"].connection_links[0].uri.reveal().find(
        "alice%3Apassword-1@"
    ) >= 0
    assert results["second"].credential.reveal() == "password-2"
    assert results["second"].connection_links[0].uri.reveal().find(
        "alice%3Apassword-2@"
    ) >= 0



def test_native_uncertain_outcome_maps_to_recovery_required(monkeypatch):
    from services.native_mutation import NativeMutationResult, NativeMutationState
    from services.vpn_contracts import VpnOperationStatus

    monkeypatch.setattr(
        adapters,
        "load_pending_hysteria_mutation",
        lambda: {"operation_id": "a" * 32, "phase": "prepared"},
    )
    monkeypatch.setattr(adapters, "recover_pending_hysteria_mutation", lambda: False)
    monkeypatch.setattr(
        adapters,
        "hysteria_add_user",
        lambda _username: NativeMutationResult(
            False,
            "rollback incomplete",
            NativeMutationState.UNCERTAIN,
            "a" * 32,
        ),
    )

    provision_service = adapters.get_vpn_client_provision_service("hysteria")
    result = provision_service.create_client("alice")

    assert result.operation.status is VpnOperationStatus.RECOVERY_REQUIRED
    assert result.operation.reconciliation_id == "a" * 32
    assert result.client.username == "alice"
    assert result.credential is None


def test_awg_provision_adapter_exports_config_and_reconciles_uncertain_ip(
    monkeypatch,
):
    from services.native_mutation import NativeMutationResult, NativeMutationState
    from services.vpn_contracts import VpnOperationStatus

    config = (
        "[Interface]\n"
        "PrivateKey = client-private\n"
        "Address = 10.66.66.10/24\n"
        "Jc = 5\nJmin = 10\nJmax = 50\n"
        "S1 = 1\nS2 = 2\nS3 = 3\nS4 = 4\n"
        "H1 = 1\nH2 = 2\nH3 = 3\nH4 = 4\n"
        "[Peer]\n"
        "PublicKey = server-public\n"
        "Endpoint = example.invalid:51820\n"
        "AllowedIPs = 0.0.0.0/0, ::/0\n"
    )
    monkeypatch.setattr(
        adapters,
        "awg_add_user",
        lambda _username: NativeMutationResult(
            True,
            "AWG client created",
            NativeMutationState.COMMITTED,
            data=NativeMutationData(
                assigned_address="10.66.66.10",
                client_config=config,
            ),
        ),
    )
    result = adapters.get_vpn_client_provision_service("awg").create_client("alice")

    assert result.operation.status is VpnOperationStatus.SUCCEEDED
    assert result.assigned_address == "10.66.66.10"
    assert result.client_config.content.reveal() == config

    operation_id = "b" * 32
    monkeypatch.setattr(adapters, "recover_pending_awg_mutation", lambda: False)
    monkeypatch.setattr(
        adapters,
        "awg_add_user",
        lambda _username: NativeMutationResult(
            False,
            "runtime rollback failed",
            NativeMutationState.UNCERTAIN,
            operation_id,
        ),
    )
    monkeypatch.setattr(
        adapters,
        "load_pending_awg_mutation",
        lambda: {
            "operation_id": operation_id,
            "username": "alice",
            "ip": "10.66.66.11",
            "phase": "prepared",
        },
    )

    uncertain = adapters.get_vpn_client_provision_service("awg").create_client("alice")

    assert uncertain.operation.status is VpnOperationStatus.RECOVERY_REQUIRED
    assert uncertain.operation.reconciliation_id == operation_id
    assert uncertain.assigned_address == "10.66.66.11"


def test_awg_provision_adapter_rejects_committed_result_without_snapshot(monkeypatch):
    from services.native_mutation import NativeMutationResult, NativeMutationState

    monkeypatch.setattr(
        adapters,
        "awg_add_user",
        lambda _username: NativeMutationResult(
            True,
            "10.66.66.10",
            NativeMutationState.COMMITTED,
        ),
    )

    with pytest.raises(RuntimeError, match="immutable client config snapshot"):
        adapters.get_vpn_client_provision_service("awg").create_client("alice")


def test_naiveproxy_provision_adapter_returns_fresh_link(monkeypatch):
    from services.native_mutation import NativeMutationResult, NativeMutationState
    from services.vpn_contracts import VpnOperationStatus

    password = "q" * 32
    monkeypatch.setattr(
        adapters,
        "naiveproxy_add_user",
        lambda _username: NativeMutationResult(
            True,
            "NaiveProxy client created",
            NativeMutationState.COMMITTED,
            data=NativeMutationData(credential=password),
        ),
    )
    monkeypatch.setattr(
        adapters,
        "naiveproxy_get_link",
        lambda _username: (
            "naive+https://alice:"
            + password
            + "@example.invalid:443?padding=true#NaiveProxy"
        ),
    )

    result = adapters.get_vpn_client_provision_service("naiveproxy").create_client(
        "alice"
    )

    assert result.operation.status is VpnOperationStatus.SUCCEEDED
    assert result.credential.reveal() == password
    assert result.connection_links[0].protocol is VpnProtocol.NAIVEPROXY


def test_provision_service_resolution_rejects_unknown_protocol():
    with pytest.raises(ValueError, match="Unknown VPN client protocol"):
        adapters.get_vpn_client_provision_service("unknown")


def test_rotation_service_is_available_only_for_hysteria():
    rotation_service = adapters.get_vpn_credential_rotation_service("hysteria")
    assert rotation_service.descriptor.protocol is VpnProtocol.HYSTERIA
    with pytest.raises(ValueError, match="does not support credential rotation"):
        adapters.get_vpn_credential_rotation_service("vless")



def test_uncertain_mutation_that_recovers_immediately_is_reported_as_failed(
    monkeypatch,
):
    from services.native_mutation import NativeMutationResult, NativeMutationState
    from services.vpn_contracts import VpnOperationStatus

    monkeypatch.setattr(
        adapters,
        "hysteria_add_user",
        lambda _username: NativeMutationResult(
            False,
            "rollback incomplete",
            NativeMutationState.UNCERTAIN,
            "c" * 32,
        ),
    )
    monkeypatch.setattr(
        adapters,
        "load_pending_hysteria_mutation",
        lambda: {"operation_id": "c" * 32, "phase": "prepared"},
    )
    monkeypatch.setattr(adapters, "recover_pending_hysteria_mutation", lambda: True)

    provision_service = adapters.get_vpn_client_provision_service("hysteria")
    result = provision_service.create_client("alice")

    assert result.operation.status is VpnOperationStatus.FAILED
    assert result.client is None
    assert "rolled back during recovery" in result.operation.message



def test_committed_journal_is_not_misreported_as_rolled_back(monkeypatch):
    from services.native_mutation import NativeMutationResult, NativeMutationState
    from services.vpn_contracts import VpnOperationStatus

    recover = Mock(return_value=True)
    monkeypatch.setattr(
        adapters,
        "hysteria_add_user",
        lambda _username: NativeMutationResult(
            False,
            "commit phase uncertain",
            NativeMutationState.UNCERTAIN,
            "d" * 32,
        ),
    )
    monkeypatch.setattr(
        adapters,
        "load_pending_hysteria_mutation",
        lambda: {"operation_id": "d" * 32, "phase": "committed"},
    )
    monkeypatch.setattr(adapters, "recover_pending_hysteria_mutation", recover)

    provision_service = adapters.get_vpn_client_provision_service("hysteria")
    result = provision_service.create_client("alice")

    assert result.operation.status is VpnOperationStatus.RECOVERY_REQUIRED
    assert result.operation.reconciliation_id == "d" * 32
    recover.assert_not_called()

def test_hysteria_status_adapter_preserves_unknown_and_offline_states(monkeypatch):
    from services.vpn_contracts import VpnClientStatusService

    monkeypatch.setattr(
        adapters,
        "load_hysteria_config",
        lambda: {"auth": {"userpass": {"alice": "secret"}}},
    )
    adapter = adapters.get_vpn_client_status_service(VpnProtocol.HYSTERIA)
    assert isinstance(adapter, VpnClientStatusService)

    monkeypatch.setattr(adapters, "get_hysteria_online", lambda: None)
    unknown = adapter.get_client_status("alice")
    assert unknown is not None
    assert unknown.online is None
    assert unknown.observed_at is not None

    monkeypatch.setattr(adapters, "get_hysteria_online", lambda: {})
    offline = adapter.get_client_status("alice")
    assert offline is not None
    assert offline.online is False
    assert offline.active_devices == 0

    assert adapter.get_client_status("missing") is None


def test_hysteria_traffic_adapter_returns_typed_cumulative_snapshot(monkeypatch):
    from services.vpn_contracts import VpnTrafficStatsService

    monkeypatch.setattr(
        adapters,
        "load_hysteria_config",
        lambda: {"auth": {"userpass": {"alice": "secret"}}},
    )
    monkeypatch.setattr(
        adapters,
        "get_hysteria_traffic",
        lambda: {"alice": {"tx": 300, "rx": 100}},
    )
    monkeypatch.setattr(
        adapters, "get_service_invocation_id", lambda _service: "b" * 32
    )
    adapter = adapters.get_vpn_traffic_stats_service(VpnProtocol.HYSTERIA)
    assert isinstance(adapter, VpnTrafficStatsService)

    snapshot = adapter.get_traffic_stats("alice")

    assert snapshot is not None
    assert snapshot.upload_bytes == 300
    assert snapshot.download_bytes == 100
    assert snapshot.observed_at is not None
    assert snapshot.counter_epoch == "b" * 32 + ":alice"
    assert adapter.get_traffic_stats("missing") is None


def test_hysteria_traffic_adapter_does_not_treat_missing_client_as_zero(
    monkeypatch,
):
    monkeypatch.setattr(
        adapters,
        "load_hysteria_config",
        lambda: {"auth": {"userpass": {"alice": "secret"}}},
    )
    monkeypatch.setattr(
        adapters,
        "get_hysteria_traffic",
        lambda: {"bob": {"tx": 7, "rx": 9}},
    )

    assert (
        adapters.get_vpn_traffic_stats_service(VpnProtocol.HYSTERIA)
        .get_traffic_stats("alice")
        is None
    )


def test_hysteria_traffic_adapter_does_not_replace_api_failure_with_zero(
    monkeypatch,
):
    monkeypatch.setattr(
        adapters,
        "load_hysteria_config",
        lambda: {"auth": {"userpass": {"alice": "secret"}}},
    )
    monkeypatch.setattr(adapters, "get_hysteria_traffic", lambda: None)

    assert (
        adapters.get_vpn_traffic_stats_service(VpnProtocol.HYSTERIA)
        .get_traffic_stats("alice")
        is None
    )


def test_protocols_without_status_capability_are_rejected():
    for protocol in (VpnProtocol.VLESS, VpnProtocol.NAIVEPROXY):
        with pytest.raises(ValueError, match="does not support client status"):
            adapters.get_vpn_client_status_service(protocol)

def test_hysteria_telemetry_adapters_return_none_when_config_is_missing(
    monkeypatch,
):
    def missing_config():
        raise FileNotFoundError("missing Hysteria config")

    monkeypatch.setattr(adapters, "load_hysteria_config", missing_config)
    status = adapters.get_vpn_client_status_service(VpnProtocol.HYSTERIA)
    traffic = adapters.get_vpn_traffic_stats_service(VpnProtocol.HYSTERIA)

    assert status.get_client_status("alice") is None
    assert traffic.get_traffic_stats("alice") is None



def test_awg_status_adapter_distinguishes_online_offline_and_unknown(monkeypatch):
    from services.vpn_contracts import VpnClientStatusService

    monkeypatch.setattr(
        adapters,
        "load_awg_registry",
        lambda: {"alice": {"pubkey": "public-key", "ip": "10.66.66.10"}},
    )
    monkeypatch.setattr(
        adapters,
        "get_runtime_peers_snapshot",
        lambda: {"public-key": Mock(public_key="public-key")},
    )
    monkeypatch.setattr(
        adapters, "get_latest_handshakes_snapshot", lambda: {"public-key": 0}
    )
    service = adapters.get_vpn_client_status_service(VpnProtocol.AWG)
    assert isinstance(service, VpnClientStatusService)
    assert service.get_client_status("alice").online is False

    monkeypatch.setattr(
        adapters, "get_latest_handshakes_snapshot", lambda: {"public-key": 1}
    )
    monkeypatch.setattr(adapters.time, "time", lambda: 100)
    fresh = service.get_client_status("alice")
    assert fresh.online is True
    assert fresh.last_activity_at is not None

    monkeypatch.setattr(
        adapters, "get_latest_handshakes_snapshot", lambda: None
    )
    unknown = service.get_client_status("alice")
    assert unknown.online is None

    monkeypatch.setattr(adapters, "get_runtime_peers_snapshot", lambda: None)
    unavailable = service.get_client_status("alice")
    assert unavailable.online is None

    monkeypatch.setattr(adapters, "get_runtime_peers_snapshot", lambda: [])
    malformed_peers = service.get_client_status("alice")
    assert malformed_peers.online is None

    monkeypatch.setattr(
        adapters,
        "get_runtime_peers_snapshot",
        lambda: {"public-key": Mock(public_key="public-key")},
    )
    monkeypatch.setattr(
        adapters,
        "get_latest_handshakes_snapshot",
        lambda: None,
    )
    malformed = service.get_client_status("alice")
    assert malformed.online is None

    def fail_handshake_snapshot():
        raise RuntimeError("wg show failed")

    monkeypatch.setattr(
        adapters,
        "get_latest_handshakes_snapshot",
        fail_handshake_snapshot,
    )
    failed_query = service.get_client_status("alice")
    assert failed_query.online is None
    assert failed_query.last_activity_at is None

    monkeypatch.setattr(adapters, "get_latest_handshakes_snapshot", lambda: [])
    malformed_shape = service.get_client_status("alice")
    assert malformed_shape.online is None

    assert service.get_client_status("missing") is None


def test_awg_traffic_adapter_returns_runtime_counters_in_bytes(monkeypatch):
    from services.vpn_contracts import VpnTrafficStatsService

    peer = Mock(public_key="public-key", tx_bytes=1234, rx_bytes=5678)
    monkeypatch.setattr(
        adapters,
        "load_awg_registry",
        lambda: {"alice": {"pubkey": "public-key", "ip": "10.66.66.10"}},
    )
    monkeypatch.setattr(
        adapters,
        "get_runtime_peers_snapshot",
        lambda: {"public-key": peer},
    )
    monkeypatch.setattr(
        adapters, "get_service_invocation_id", lambda _service: "a" * 32
    )
    service = adapters.get_vpn_traffic_stats_service(VpnProtocol.AWG)
    assert isinstance(service, VpnTrafficStatsService)
    snapshot = service.get_traffic_stats("alice")
    assert snapshot is not None
    # On the server, AWG's rx is client upload and tx is client download.
    assert snapshot.upload_bytes == 5678
    assert snapshot.download_bytes == 1234
    assert snapshot.observed_at is not None
    assert snapshot.counter_epoch == "a" * 32 + ":public-key"

    monkeypatch.setattr(adapters, "get_runtime_peers_snapshot", lambda: None)
    assert service.get_traffic_stats("alice") is None

    monkeypatch.setattr(adapters, "get_runtime_peers_snapshot", lambda: [])
    assert service.get_traffic_stats("alice") is None

    monkeypatch.setattr(
        adapters,
        "get_runtime_peers_snapshot",
        lambda: {"public-key": object()},
    )
    assert service.get_traffic_stats("alice") is None

    monkeypatch.setattr(
        adapters,
        "get_runtime_peers_snapshot",
        lambda: {"public-key": Mock(tx_bytes=-1, rx_bytes=5678)},
    )
    assert service.get_traffic_stats("alice") is None
    assert service.get_traffic_stats("missing") is None




def test_awg_status_and_traffic_treat_malformed_registry_as_unavailable(monkeypatch):
    monkeypatch.setattr(adapters, "load_awg_registry", lambda: None)

    status = adapters.get_vpn_client_status_service(VpnProtocol.AWG)
    traffic = adapters.get_vpn_traffic_stats_service(VpnProtocol.AWG)

    assert status.get_client_status("alice") is None
    assert traffic.get_traffic_stats("alice") is None

    monkeypatch.setattr(adapters, "load_awg_registry", lambda: [])
    assert status.get_client_status("alice") is None
    assert traffic.get_traffic_stats("alice") is None

    def corrupt_registry():
        raise RuntimeError("AWG registry is corrupted")

    monkeypatch.setattr(adapters, "load_awg_registry", corrupt_registry)
    assert status.get_client_status("alice") is None
    assert traffic.get_traffic_stats("alice") is None



def test_vless_traffic_adapter_uses_last_successful_xray_snapshot(monkeypatch):
    from services.vpn_contracts import VpnTrafficStatsService

    monkeypatch.setattr(
        adapters,
        "load_xray_config",
        lambda: {
            "inbounds": [
                {
                    "protocol": "vless",
                    "port": 443,
                    "settings": {
                        "clients": [
                            {
                                "email": "alice",
                                "id": "00000000-0000-0000-0000-000000000001",
                            }
                        ],
                    },
                }
            ]
        },
    )
    monkeypatch.setattr(
        adapters,
        "load_usage_strict",
        lambda: {
            "clients": {
                "alice": {
                    "proto": "vless",
                    "_snap_up": 1234,
                    "_snap_down": 5678,
                    "_source_observed_at": "2026-12-31T18:00:00+00:00",
                    "_counter_epoch": "xray-invocation:uuid-alice",
                }
            }
        },
    )
    service = adapters.get_vpn_traffic_stats_service(VpnProtocol.VLESS)
    assert isinstance(service, VpnTrafficStatsService)
    snapshot = service.get_traffic_stats("alice")
    assert snapshot is not None
    assert snapshot.upload_bytes == 1234
    assert snapshot.download_bytes == 5678
    assert snapshot.observed_at.isoformat() == "2026-12-31T18:00:00+00:00"
    assert snapshot.counter_epoch == "xray-invocation:uuid-alice"
    assert service.get_traffic_stats("missing") is None


def test_vless_traffic_adapter_rejects_missing_or_invalid_snapshot(monkeypatch):
    monkeypatch.setattr(
        adapters,
        "load_xray_config",
        lambda: {
            "inbounds": [
                {
                    "protocol": "vless",
                    "port": 443,
                    "settings": {
                        "clients": [
                            {
                                "email": "alice",
                                "id": "00000000-0000-0000-0000-000000000001",
                            }
                        ],
                    },
                }
            ]
        },
    )
    cases = [
        {"proto": "vless", "_snap_up": 0, "_snap_down": 0},
        {
            "proto": "vless",
            "_snap_up": True,
            "_snap_down": 10,
            "_source_observed_at": "2026-12-31T18:00:00+00:00",
        },
        {
            "proto": "vless",
            "_snap_up": 10,
            "_snap_down": 20,
            "_source_observed_at": "2026-12-31T18:00:00",
        },
    ]
    for record in cases:
        monkeypatch.setattr(
            adapters,
            "load_usage_strict",
            lambda record=record: {"clients": {"alice": record}},
        )
        assert (
            adapters.get_vpn_traffic_stats_service(VpnProtocol.VLESS)
            .get_traffic_stats("alice")
            is None
        )



def test_naiveproxy_traffic_adapter_reads_cumulative_access_log_counters(monkeypatch):
    from services.vpn_contracts import VpnTrafficStatsService

    monkeypatch.setattr(
        adapters,
        "load_naive_config",
        lambda: {"users": {"alice": "secret"}},
    )
    counters = {"alice": {"uplink": 2048, "downlink": 4096}}
    monkeypatch.setattr(
        adapters,
        "collect_access_log_traffic",
        lambda *_args: counters,
    )
    monkeypatch.setattr(
        adapters,
        "load_naiveproxy_traffic_state",
        lambda *_args: {
            "observed_at": "2026-12-31T18:10:00+00:00",
            "generation_id": "a" * 32,
        },
    )
    service = adapters.get_vpn_traffic_stats_service(VpnProtocol.NAIVEPROXY)
    assert isinstance(service, VpnTrafficStatsService)
    snapshot = service.get_traffic_stats("alice")
    assert snapshot is not None
    assert snapshot.upload_bytes == 2048
    assert snapshot.download_bytes == 4096
    assert snapshot.observed_at.isoformat() == "2026-12-31T18:10:00+00:00"
    assert snapshot.counter_epoch == "a" * 32


def test_naiveproxy_traffic_adapter_rejects_invalid_generation_id(monkeypatch):
    monkeypatch.setattr(
        adapters,
        "load_naive_config",
        lambda: {"users": {"alice": "secret"}},
    )
    monkeypatch.setattr(
        adapters,
        "collect_access_log_traffic",
        lambda *_args: {"alice": {"uplink": 2048, "downlink": 4096}},
    )
    monkeypatch.setattr(
        adapters,
        "load_naiveproxy_traffic_state",
        lambda *_args: {
            "observed_at": "2026-12-31T18:10:00+00:00",
            "generation_id": "not-a-generation",
        },
    )

    assert (
        adapters.get_vpn_traffic_stats_service(VpnProtocol.NAIVEPROXY)
        .get_traffic_stats("alice")
        is None
    )


def test_naiveproxy_traffic_adapter_returns_none_without_observed_snapshot(monkeypatch):
    monkeypatch.setattr(
        adapters,
        "load_naive_config",
        lambda: {"users": {"alice": "secret"}},
    )
    monkeypatch.setattr(
        adapters,
        "collect_access_log_traffic",
        lambda *_args: {"alice": {"uplink": 0, "downlink": 0}},
    )
    monkeypatch.setattr(
        adapters,
        "load_naiveproxy_traffic_state",
        lambda *_args: {"clients": {"alice": {"uplink": 0, "downlink": 0}}},
    )
    assert (
        adapters.get_vpn_traffic_stats_service(VpnProtocol.NAIVEPROXY)
        .get_traffic_stats("alice")
        is None
    )


def test_native_failure_messages_are_redacted_and_legacy_tuples_rejected():
    from services.native_mutation import NativeMutationResult, NativeMutationState
    from services.vpn_contracts import VpnOperationStatus

    secret_message = (
        "rollback failed: private_key=client-secret password=token-secret"
    )

    outcome = adapters._native_operation(
        NativeMutationResult(
            False,
            secret_message,
            NativeMutationState.NOT_COMMITTED,
        )
    )
    assert outcome.operation.status is VpnOperationStatus.FAILED
    assert outcome.operation.message == (
        "VPN mutation failed; inspect server logs for details"
    )
    assert "client-secret" not in outcome.operation.message
    assert "token-secret" not in outcome.operation.message
    assert outcome.data.empty

    with pytest.raises(TypeError, match="must return NativeMutationResult"):
        adapters._native_operation((False, secret_message))


def test_awg_status_adapter_rejects_future_and_exact_threshold_handshakes(
    monkeypatch,
):
    monkeypatch.setattr(
        adapters,
        "load_awg_registry",
        lambda: {"alice": {"pubkey": "public-key", "ip": "10.66.66.10"}},
    )
    monkeypatch.setattr(
        adapters,
        "get_runtime_peers_snapshot",
        lambda: {"public-key": Mock(public_key="public-key")},
    )
    monkeypatch.setattr(adapters.time, "time", lambda: 1000)
    service = adapters.get_vpn_client_status_service(VpnProtocol.AWG)

    monkeypatch.setattr(
        adapters,
        "get_latest_handshakes_snapshot",
        lambda: {"public-key": 700},
    )
    assert service.get_client_status("alice").online is False

    monkeypatch.setattr(
        adapters,
        "get_latest_handshakes_snapshot",
        lambda: {"public-key": 1001},
    )
    future = service.get_client_status("alice")
    assert future.online is None
    assert future.last_activity_at is None

def test_awg_adapter_preserves_recovery_result_when_journal_is_unreadable(
    monkeypatch,
):
    from services.native_mutation import NativeMutationResult, NativeMutationState
    from services.vpn_contracts import VpnOperationStatus

    operation_id = "a" * 32
    monkeypatch.setattr(
        adapters,
        "awg_add_user",
        lambda _username: NativeMutationResult(
            False,
            "AWG create journal publication is uncertain",
            NativeMutationState.UNCERTAIN,
            operation_id,
        ),
    )

    def unreadable_journal():
        raise RuntimeError("journal JSON is corrupted")

    monkeypatch.setattr(adapters, "load_pending_awg_mutation", unreadable_journal)

    result = adapters.get_vpn_client_provision_service("awg").create_client("alice")

    assert result.operation.status is VpnOperationStatus.RECOVERY_REQUIRED
    assert result.operation.reconciliation_id == operation_id
    assert result.client.username == "alice"
    assert result.assigned_address is None
    assert result.client_config is None
