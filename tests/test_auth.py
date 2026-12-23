from app.models import User

from .conftest import register


def test_register_and_login(client):
    assert register(client).status_code == 302
    client.post("/logout")
    res = client.post("/login", data={"username": "alice", "password": "CorrectHorse42"})
    assert res.status_code == 302 and "/chat" in res.headers["Location"]


def test_generic_error_for_unknown_user_and_bad_password(client):
    register(client)
    client.post("/logout")
    a = client.post("/login", data={"username": "nobody", "password": "x"}).get_data(as_text=True)
    b = client.post("/login", data={"username": "alice", "password": "x"}).get_data(as_text=True)
    assert "Incorrect username or password." in a and "Incorrect username or password." in b


def test_lockout_after_repeated_failures(client, app):
    register(client)
    client.post("/logout")
    for _ in range(app.config["LOGIN_MAX_ATTEMPTS"]):
        client.post("/login", data={"username": "alice", "password": "wrong"})
    res = client.post("/login", data={"username": "alice", "password": "CorrectHorse42"})
    assert "Too many failed attempts" in res.get_data(as_text=True)
    assert User.query.filter_by(username="alice").first().is_locked()


def test_open_redirect_blocked(client):
    register(client)
    client.post("/logout")
    res = client.post("/login?next=https://evil.example", data={"username": "alice", "password": "CorrectHorse42"})
    assert "evil.example" not in res.headers["Location"]


def test_chat_requires_login(client):
    assert client.get("/chat").status_code == 302
    assert client.post("/api/chat", json={"message": "hi"}).status_code in (302, 401)


def test_password_change_invalidates_sessions(auth_client):
    res = auth_client.post("/account/password", data={
        "current_password": "CorrectHorse42", "new_password": "BatteryStaple77", "confirm": "BatteryStaple77"})
    assert res.status_code == 302
    assert auth_client.get("/chat").status_code == 302  # signed out
