import asyncio

from app.store.models import SessionState


class SessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, SessionState] = {}
        self._lock = asyncio.Lock()

    async def get(self, session_id: str) -> SessionState | None:
        return self._sessions.get(session_id)

    async def put(self, session: SessionState) -> None:
        async with self._lock:
            self._sessions[session.session_id] = session

    async def clear(self) -> None:
        async with self._lock:
            self._sessions.clear()


session_store = SessionStore()