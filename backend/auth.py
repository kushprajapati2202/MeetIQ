"""
Optional access token. With SMARTMOM_TOKEN set, every API, WebSocket and file
request must carry it: the sign-in page stores a cookie (so <audio> and the
wake-word WebSocket work too), and scripts can send "Authorization: Bearer".
Without it the app stays open, as before, to anyone who can reach it.
"""
import hashlib
import hmac
from http.cookies import SimpleCookie

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from backend.config import SMARTMOM_TOKEN

COOKIE = "smartmom_session"
PROTECTED = ("/api", "/archive_meetings", "/storage", "/docs", "/redoc", "/openapi.json")
OPEN = ("/api/auth/",)


def _session_value(token: str) -> str:
    # The cookie holds a digest, not the token itself.
    return hashlib.sha256(f"smartmom:{token}".encode()).hexdigest()


def _authorised(headers: dict) -> bool:
    if not SMARTMOM_TOKEN:
        return True
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer ") and hmac.compare_digest(auth[7:].strip(), SMARTMOM_TOKEN):
        return True
    cookie = SimpleCookie()
    try:
        cookie.load(headers.get("cookie", ""))
    except Exception:
        return False
    value = cookie.get(COOKIE)
    return bool(value) and hmac.compare_digest(value.value, _session_value(SMARTMOM_TOKEN))


class TokenAuthMiddleware:
    """Pure ASGI so it covers WebSockets as well as HTTP."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or not SMARTMOM_TOKEN:
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if not path.startswith(PROTECTED) or path.startswith(OPEN):
            return await self.app(scope, receive, send)
        if scope.get("method") == "OPTIONS":  # CORS pre-flight carries no credentials
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        if _authorised(headers):
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4401})
            return
        body = b'{"detail":"Sign in required"}'
        await send({"type": "http.response.start", "status": 401,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    token: str


@router.get("/status")
def auth_status(request: Request):
    headers = {k.lower(): v for k, v in request.headers.items()}
    return {"required": bool(SMARTMOM_TOKEN), "authenticated": _authorised(headers)}


@router.post("/login")
def login(req: LoginRequest, response: Response):
    if not SMARTMOM_TOKEN:
        return {"authenticated": True}
    if not hmac.compare_digest(req.token.strip(), SMARTMOM_TOKEN):
        raise HTTPException(status_code=401, detail="Wrong access token")
    response.set_cookie(COOKIE, _session_value(SMARTMOM_TOKEN), max_age=30 * 24 * 3600,
                        httponly=True, samesite="lax", path="/")
    return {"authenticated": True}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {"authenticated": False}
