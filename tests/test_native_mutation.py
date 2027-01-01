import pytest

from services.native_mutation import (
    NativeMutationResult,
    NativeMutationState,
    NativeRollbackError,
)


def test_native_mutation_result_preserves_legacy_tuple_behavior_and_recovery_id():
    result = NativeMutationResult(
        False,
        "rollback incomplete",
        NativeMutationState.UNCERTAIN,
        "a" * 32,
    )

    success, message = result
    assert success is False
    assert message == "rollback incomplete"
    assert len(result) == 2
    assert result[0] is False
    assert result[1] == "rollback incomplete"
    assert result == (False, "rollback incomplete")
    assert result.operation_id == "a" * 32


def test_native_mutation_result_is_unhashable_because_it_compares_equal_to_tuple():
    result = NativeMutationResult(
        True,
        "credential",
        NativeMutationState.COMMITTED,
    )

    with pytest.raises(TypeError):
        hash(result)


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
    result = NativeMutationResult(
        True,
        "10.66.66.10",
        NativeMutationState.COMMITTED,
        payload="[Interface]\\nPrivateKey = highly-sensitive-key",
    )

    assert "highly-sensitive-key" not in repr(result)
    assert "<redacted>" in repr(result)
    assert result.payload == "[Interface]\\nPrivateKey = highly-sensitive-key"
