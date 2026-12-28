"""Short-lived, chat-scoped admin workflow drafts with actor ownership."""

def draft_owner_id(source, chat_id):
    """Return the Telegram actor ID, falling back for private-chat test doubles."""
    user = getattr(source, "from_user", None)
    actor_id = getattr(user, "id", None)
    return actor_id if actor_id is not None else chat_id


def is_draft_owner(store, chat_id, source):
    """Return whether the sender owns the currently live chat draft."""
    draft = store.get(chat_id)
    return (
        isinstance(draft, dict)
        and draft.get("owner_id") == draft_owner_id(source, chat_id)
    )


def get_owned_draft(store, chat_id, source):
    """Return a live draft only to the admin who started that workflow."""
    if not is_draft_owner(store, chat_id, source):
        return None
    return store.get(chat_id)
