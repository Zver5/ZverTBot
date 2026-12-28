from types import SimpleNamespace

from utils.admin_drafts import draft_owner_id, get_owned_draft, is_draft_owner
from utils.ttl_dict import TTLDict


def test_draft_owner_uses_telegram_actor_id():
    source = SimpleNamespace(from_user=SimpleNamespace(id=1234))

    assert draft_owner_id(source, 99) == 1234


def test_draft_owner_falls_back_to_chat_id_for_private_chat_test_doubles():
    assert draft_owner_id(SimpleNamespace(), 99) == 99


def test_draft_is_only_visible_to_its_owner():
    drafts = {99: {"owner_id": 1234, "resource": {"tag": "owned"}}}
    owner = SimpleNamespace(from_user=SimpleNamespace(id=1234))
    other = SimpleNamespace(from_user=SimpleNamespace(id=5678))

    assert get_owned_draft(drafts, 99, owner) is drafts[99]
    assert get_owned_draft(drafts, 99, other) is None


def test_expired_admin_draft_is_removed_automatically():
    now = [100.0]
    drafts = TTLDict(ttl=900, clock=lambda: now[0])
    drafts[99] = {"owner_id": 1234}
    now[0] = 1000.0
    source = SimpleNamespace(from_user=SimpleNamespace(id=1234))

    assert get_owned_draft(drafts, 99, source) is None
    assert len(drafts) == 0


def test_draft_owner_check_distinguishes_foreign_admin_and_expired_draft():
    now = [100.0]
    drafts = TTLDict(ttl=5, clock=lambda: now[0])
    drafts[99] = {"owner_id": 1234}
    owner = SimpleNamespace(from_user=SimpleNamespace(id=1234))
    other_admin = SimpleNamespace(from_user=SimpleNamespace(id=5678))

    assert is_draft_owner(drafts, 99, owner) is True
    assert is_draft_owner(drafts, 99, other_admin) is False

    now[0] = 105.0
    assert is_draft_owner(drafts, 99, owner) is False
    assert 99 not in drafts
