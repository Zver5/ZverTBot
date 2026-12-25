import pytest

from services.xray import inbound_registry


def test_inbound_names_are_persisted_by_stable_tag(tmp_path, monkeypatch):
    monkeypatch.setattr(
        inbound_registry, "INBOUND_REGISTRY", tmp_path / "xray_inbound_registry.json"
    )

    inbound_registry.save_inbound_name("in-58419-tcp", "Основной VPN")

    assert inbound_registry.get_inbound_name("in-58419-tcp") == "Основной VPN"
    assert inbound_registry.get_inbound_name("legacy-inbound") == "legacy-inbound"


def test_renaming_changes_only_display_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr(
        inbound_registry, "INBOUND_REGISTRY", tmp_path / "xray_inbound_registry.json"
    )
    inbound_registry.save_inbound_name("in-58419-tcp", "Старое название")
    inbound_registry.save_inbound_name("in-58419-tcp", "Резервный VPN")

    assert inbound_registry.load_registry()["names"] == {
        "in-58419-tcp": "Резервный VPN"
    }


@pytest.mark.parametrize("name", ["", "   ", "x" * 49, "line\\nbreak"])
def test_invalid_display_names_are_rejected(tmp_path, monkeypatch, name):
    monkeypatch.setattr(
        inbound_registry, "INBOUND_REGISTRY", tmp_path / "xray_inbound_registry.json"
    )

    with pytest.raises(ValueError, match="от 1 до 48"):
        inbound_registry.save_inbound_name("in-58419-tcp", name)


def test_deleted_inbound_name_is_removed_without_touching_other_names(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        inbound_registry, "INBOUND_REGISTRY", tmp_path / "xray_inbound_registry.json"
    )
    inbound_registry.save_inbound_name("in-11111-tcp", "Первый")
    inbound_registry.save_inbound_name("in-22222-tcp", "Второй")

    inbound_registry.delete_inbound_name("in-11111-tcp")

    assert inbound_registry.load_registry()["names"] == {
        "in-22222-tcp": "Второй"
    }
