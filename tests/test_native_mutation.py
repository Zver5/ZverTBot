import pytest

from services.native_mutation import (
    NativeMutationData,
    NativeMutationResult,
    NativeMutationState,
    NativeRollbackError,
)


def test_native_mutation_result_exposes_only_typed_fields():
    result = NativeMutationResult(
        False,
        "rollback incomplete",
        NativeMutationState.UNCERTAIN,
        "a" * 32,
    )

    assert result.success is False
    assert result.message == "rollback incomplete"
    assert result.state is NativeMutationState.UNCERTAIN
    assert result.operation_id == "a" * 32
    assert result.uncertain is True
    assert result != (False, "rollback incomplete")
    with pytest.raises(TypeError):
        iter(result)
    with pytest.raises(TypeError):
        len(result)
    with pytest.raises(TypeError):
        result[0]


def test_native_mutation_result_equality_is_typed_and_hashable():
    result = NativeMutationResult(
        True,
        "credential",
        NativeMutationState.COMMITTED,
    )
    equivalent = NativeMutationResult(
        True,
        "credential",
        NativeMutationState.COMMITTED,
    )

    assert result == equivalent
    assert hash(result) == hash(equivalent)


def test_native_rollback_error_carries_reconciliation_id():
    error = NativeRollbackError(
        "rollback incomplete",
        ("restore config failed",),
        operation_id="b" * 32,
    )

    assert error.operation_id == "b" * 32
    assert error.rollback_errors == ("restore config failed",)


def test_native_mutation_repr_redacts_success_credential():
    result = NativeMutationResult(
        True,
        "client created",
        NativeMutationState.COMMITTED,
        data=NativeMutationData(credential="highly-sensitive-password"),
    )

    assert "highly-sensitive-password" not in repr(result)
    assert "<redacted>" in repr(result)


def test_native_mutation_repr_redacts_typed_awg_snapshot():
    secret_config = "[Interface]\nPrivateKey = highly-sensitive-key"
    result = NativeMutationResult(
        True,
        "AWG client created",
        NativeMutationState.COMMITTED,
        data=NativeMutationData(
            assigned_address="10.66.66.10",
            client_config=secret_config,
        ),
    )

    assert "highly-sensitive-key" not in repr(result)
    assert "<redacted>" in repr(result)
    assert result.data.client_config == secret_config


def test_native_mutation_data_rejects_unpaired_awg_snapshot_and_mixed_data():
    with pytest.raises(ValueError, match="must be supplied together"):
        NativeMutationData(assigned_address="10.66.66.10")
    with pytest.raises(ValueError, match="cannot be combined"):
        NativeMutationData(
            credential="secret",
            assigned_address="10.66.66.10",
            client_config="[Interface]",
        )


@pytest.mark.parametrize(
    "operation_id",
    ["", " ", "\\t", "\\n"],
)
def test_native_mutation_result_rejects_blank_operation_id(operation_id):
    with pytest.raises(ValueError, match="operation_id must be a non-empty"):
        NativeMutationResult(
            False,
            "rollback incomplete",
            NativeMutationState.UNCERTAIN,
            operation_id,
        )


@pytest.mark.parametrize(
    "operation_id",
    ["", " ", "\\t", "\\n"],
)
def test_native_rollback_error_rejects_blank_operation_id(operation_id):
    with pytest.raises(ValueError, match="operation_id must be a non-empty"):
        NativeRollbackError(
            "rollback incomplete",
            ("restore config failed",),
            operation_id=operation_id,
        )
