from cryptoquant.db import User
from tests.conftest import PW, signup


def test_register_login_me_and_default_paper_bot(client, S):
    h = signup(client)
    assert client.get("/api/auth/me", headers=h).json()["email"] == "a@example.com"
    st = client.get("/api/status", headers=h).json()
    assert st["mode"] == "paper" and st["label"] == "PAPER"
    s = client.get("/api/settings", headers=h).json()
    assert s["mode"] == "paper" and s["symbols"] and "password" not in str(s)
    r = client.post("/api/auth/login", json=dict(email="A@Example.com", password=PW))
    assert r.status_code == 200


def test_requires_auth_everywhere(client):
    for path in ("/api/status", "/api/positions", "/api/trades", "/api/settings", "/api/exchange/accounts",
                 "/api/mode/validation", "/api/admin/users"):
        assert client.get(path).status_code == 401, path
    assert client.get("/api/status", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_weak_password_duplicate_and_terms(client):
    r = client.post("/api/auth/register", json=dict(email="b@example.com", password="short", accept_terms=True))
    assert r.status_code == 400
    r = client.post("/api/auth/register", json=dict(email="b@example.com", password=PW, accept_terms=False))
    assert r.status_code == 400
    signup(client, "b@example.com")
    r = client.post("/api/auth/register", json=dict(email="B@example.com", password=PW, accept_terms=True))
    assert r.status_code == 400


def test_login_failure_is_generic_and_locks_after_repeated_failures(client):
    signup(client, "c@example.com")
    bad = [client.post("/api/auth/login", json=dict(email="c@example.com", password="Wrong-pass-1!")) for _ in range(5)]
    assert all(r.status_code == 401 for r in bad)
    assert client.post("/api/auth/login", json=dict(email="nobody@example.com", password="x")).json() == \
        bad[0].json()                                     # same message: no user enumeration
    locked = client.post("/api/auth/login", json=dict(email="c@example.com", password=PW))
    assert locked.status_code == 429                     # correct password is refused while locked


def test_logout_all_and_password_change_revoke_old_tokens(client):
    h = signup(client, "d@example.com")
    assert client.post("/api/auth/logout-all", headers=h).status_code == 200
    assert client.get("/api/status", headers=h).status_code == 401
    h2 = {"Authorization": "Bearer " + client.post("/api/auth/login", json=dict(
        email="d@example.com", password=PW)).json()["token"]}
    r = client.post("/api/auth/change-password", headers=h2, json=dict(current_password=PW, new_password="N3w-Passw0rd!!"))
    assert r.status_code == 200
    assert client.get("/api/status", headers=h2).status_code == 401
    assert client.get("/api/status", headers={"Authorization": "Bearer " + r.json()["token"]}).status_code == 200


def test_suspended_user_loses_access_and_registration_can_be_closed(client, S, settings):
    h = signup(client, "e@example.com")
    with S() as db:
        u = db.query(User).filter_by(email="e@example.com").one()
        u.status = "suspended"; db.commit()
    assert client.get("/api/status", headers=h).status_code == 401
    settings.allow_registration = False
    r = client.post("/api/auth/register", json=dict(email="f@example.com", password=PW, accept_terms=True))
    assert r.status_code == 403


def test_non_admin_cannot_use_admin_api(client):
    h = signup(client, "g@example.com")
    assert client.get("/api/admin/users", headers=h).status_code == 403
    assert client.post("/api/admin/halt-live", headers=h, json=dict(halt=True)).status_code == 403
