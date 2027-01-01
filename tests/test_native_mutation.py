import pytest

from services.native_mutation import (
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
        "highly-sensitive-password",
        NativeMutationState.COMMITTED,
    )

    assert "highly-sensitive-password" not in repr(result)
    assert "<redacted>" in repr(result)


def test_native_mutation_repr_redacts_private_payload():
    secret_payload = "[Interface]\nPrivateKey = highly-sensitive-key"
    result = NativeMutationResult(
        True,
        "10.66.66.10",
        NativeMutationState.COMMITTED,
        payload=secret_payload,
    )

    assert "highly-sensitive-key" not in repr(result)
    assert "<redacted>" in repr(result)
    assert result.payload == secret_payload
