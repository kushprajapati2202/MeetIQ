import pytest

from backend import auth


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setattr(auth, "SMARTMOM_TOKEN", "s3cret")


def test_open_without_token(client):
    assert client.get("/api/meetings").status_code == 200
    assert client.get("/api/auth/status").json() == {"required": False, "authenticated": True}


def test_token_required(client, token):
    assert client.get("/api/meetings").status_code == 401
    assert client.get("/archive_meetings/x.wav").status_code == 401
    assert client.get("/api/auth/status").json() == {"required": True, "authenticated": False}
    assert client.post("/api/auth/login", json={"token": "wrong"}).status_code == 401


def test_login_cookie_and_bearer(client, token):
    assert client.post("/api/auth/login", json={"token": "s3cret"}).status_code == 200
    assert client.get("/api/meetings").status_code == 200  # cookie kept by the client
    client.post("/api/auth/logout")
    client.cookies.clear()
    assert client.get("/api/meetings").status_code == 401
    assert client.get("/api/meetings", headers={"Authorization": "Bearer s3cret"}).status_code == 200


def test_websocket_rejected_without_token(client, token):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/rio/wake"):
            pass
