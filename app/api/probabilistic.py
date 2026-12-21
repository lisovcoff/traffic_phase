"""Independent, in-memory trajectory streams. A single worker owns a session."""

from threading import RLock
import time, uuid
from typing import Literal
from app.core.probabilistic.resilient_online import V2_SESSIONS
from app.core.probabilistic.semi_online import SemiSession
from fastapi import APIRouter, HTTPException
from app.core.probabilistic.online import Packet, Session

router = APIRouter(prefix="/api/probabilistic", tags=["probabilistic"])
_sessions = {}
_lock = RLock()


@router.post("/sessions")
def create(
    model: Literal[
        "bayes", "hsmm", "bayes_v2", "hsmm_v2", "bayes_v2_raw", "hsmm_v2_raw"
    ] = "bayes",
):
    with _lock:
        now = time.monotonic()
        for k, (_, last) in list(_sessions.items()):
            if now - last > 1800:
                _sessions.pop(k)
        if len(_sessions) >= 32:
            raise HTTPException(429, "session capacity")
        key = uuid.uuid4().hex
        factory = {
            "bayes": Session,
            "hsmm": SemiSession,
            **V2_SESSIONS,
        }[model]
        _sessions[key] = (factory(), now)
        return {"session": key}


@router.post("/sessions/{key}/packets")
def push(key: str, packet: Packet):
    with _lock:
        if key not in _sessions:
            raise HTTPException(404, "unknown session")
        s, last = _sessions[key]
        if time.monotonic() - last > 1800:
            del _sessions[key]
            raise HTTPException(410, "expired session")
        try:
            result = s.push(packet)
        except ValueError as ex:
            raise HTTPException(422, str(ex)) from ex
        _sessions[key] = (s, time.monotonic())
        return result


@router.delete("/sessions/{key}")
def close(key: str):
    with _lock:
        return {"closed": _sessions.pop(key, None) is not None}
