"""Short-lived, chat-scoped admin workflow drafts with actor ownership."""

def draft_owner_id(source, chat_id):
    """Return the Telegram actor ID, falling back for private-chat test doubles."""
    user = getattr(source, "from_user", None)
    actor_id = getattr(user, "id", None)
    if isinstance(actor_id, int) and not isinstance(actor_id, bool):
        return actor_id
    return chat_id


def get_owned_draft(store, chat_id, source):
    """Return a live draft only to the admin who started that workflow."""
    draft = store.get(chat_id)
    if not isinstance(draft, dict):
        return None
    if draft.get("owner_id") != draft_owner_id(source, chat_id):
        return None
    return draft
