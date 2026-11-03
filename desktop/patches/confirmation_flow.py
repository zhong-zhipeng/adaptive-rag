"""Enable text confirmations in the bundled RAG web UI.

The upstream CLI already accepts /y /yes /确认; the web UI only accepted the
confirm button's action id. This patch maps plain text confirmation to the
latest pending action for the same session/user.
Idempotent: safe to run on every rebuild.
"""
from pathlib import Path
import sys

root = Path(sys.argv[1])

_chat = (root / "app/services/chat_service.py").read_text(encoding="utf-8")
if "_CONFIRM_TEXTS" in _chat and "text not in _CONFIRM_TEXTS" in _chat:
    print("web text confirmation patch already applied")
    raise SystemExit(0)


def edit(rel, old, new, label):
    path = root / rel
    s = path.read_text(encoding="utf-8")
    if new in s:
        return
    count = s.count(old)
    if count != 1:
        raise SystemExit(f"{label}: expected 1 anchor in {rel}, got {count}")
    path.write_text(s.replace(old, new, 1), encoding="utf-8")


edit(
    "app/services/chat_service.py",
    "logger = logging.getLogger(__name__)\n",
    "logger = logging.getLogger(__name__)\n\n_CONFIRM_TEXTS = {\"确认\", \"确认执行\", \"继续\", \"y\", \"yes\", \"是\", \"好的\"}\n",
    "confirm texts",
)

edit(
    "app/services/chat_service.py",
    """    def _resolve_confirmation(self, request: ChatRequest, session_id: str) -> ActionProposal | None:
        if not request.confirm_action_id:
            return None
        pending = self._pending_actions.get(request.confirm_action_id)
""",
    """    def _resolve_confirmation(self, request: ChatRequest, session_id: str) -> ActionProposal | None:
        if not request.confirm_action_id:
            text = request.message.strip().lower()
            if text not in _CONFIRM_TEXTS:
                return None
            now = time.monotonic()
            candidates = [
                value
                for value in self._pending_actions.values()
                if value.session_id == session_id
                and value.user_id == request.user_id
                and value.expires_at > now
            ]
            if not candidates:
                return None
            chosen = max(candidates, key=lambda value: value.expires_at)
            self._pending_actions.pop(chosen.action.action_id, None)
            request.confirm_action_id = chosen.action.action_id
            return chosen.action
        pending = self._pending_actions.get(request.confirm_action_id)
""",
    "text confirmation",
)

print("web text confirmation patch applied")
