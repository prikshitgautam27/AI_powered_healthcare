from .conftest import ask, register


def _conv_id(events):
    return next(e["id"] for e in events if e["type"] == "conversation")


def test_history_is_saved_and_retrievable(auth_client):
    cid = _conv_id(ask(auth_client, "What are the symptoms of diabetes?"))
    ask(auth_client, "How is hypertension treated?", cid)

    convs = auth_client.get("/api/conversations").get_json()["conversations"]
    assert len(convs) == 1 and convs[0]["message_count"] == 4

    data = auth_client.get(f"/api/conversations/{cid}").get_json()
    assert [m["role"] for m in data["messages"]] == ["user", "assistant", "user", "assistant"]
    assert data["messages"][1]["sources"]


def test_history_search(auth_client):
    ask(auth_client, "What are the symptoms of diabetes?")
    ask(auth_client, "What causes migraine headaches?")
    hits = auth_client.get("/api/conversations?q=migraine").get_json()["conversations"]
    assert len(hits) == 1 and "migraine" in hits[0]["title"].lower()


def test_rename_and_delete(auth_client):
    cid = _conv_id(ask(auth_client, "What causes migraine headaches?"))
    assert auth_client.patch(f"/api/conversations/{cid}", json={"title": "Headaches"}).status_code == 200
    assert auth_client.get(f"/api/conversations/{cid}").get_json()["conversation"]["title"] == "Headaches"
    assert auth_client.delete(f"/api/conversations/{cid}").status_code == 200
    assert auth_client.get(f"/api/conversations/{cid}").status_code == 404


def test_users_cannot_read_each_others_history(client):
    register(client, "alice")
    cid = _conv_id(ask(client, "What are the symptoms of diabetes?"))
    client.post("/logout")
    register(client, "bob", "AnotherPass99")
    assert client.get(f"/api/conversations/{cid}").status_code == 404
    assert client.delete(f"/api/conversations/{cid}").status_code == 404
    assert client.get("/api/conversations").get_json()["conversations"] == []
    res = client.post("/api/chat", json={"message": "hello there friend", "conversation_id": cid})
    assert res.status_code == 404


def test_export_and_account_deletion(auth_client):
    ask(auth_client, "What are the symptoms of diabetes?")
    export = auth_client.get("/account/export").get_json()
    assert export["conversations"][0]["messages"][0]["content"] == "What are the symptoms of diabetes?"
    auth_client.post("/account/delete", data={"password": "CorrectHorse42"})
    assert auth_client.post("/login", data={"username": "alice", "password": "CorrectHorse42"}).status_code == 200
