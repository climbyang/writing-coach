import pytest
from starlette.testclient import TestClient

from wcoach.auth import Auth
from wcoach.http import build_app


@pytest.fixture
def setup(store, writing, clock):
    submitted: list[int] = []
    auth = Auth(store, frozenset({"testclient"}))
    app = build_app(auth, writing, None, web_dir=None, clock=clock, on_submitted=submitted.append)
    client = TestClient(app)
    code = auth.new_pair_code(clock())
    page = client.get(f"/pair?code={code}")
    assert page.status_code == 200
    token = page.text.split('"wc_token", "')[1].split('"')[0]
    client.headers["Authorization"] = f"Bearer {token}"
    return client, auth, submitted


def test_unknown_ip_or_bad_token_403(store, writing, clock):
    auth = Auth(store, frozenset({"10.0.0.9"}))
    client = TestClient(build_app(auth, writing, None, web_dir=None, clock=clock))
    assert client.get("/api/today").status_code == 403
    auth2 = Auth(store, frozenset({"testclient"}))
    client2 = TestClient(build_app(auth2, writing, None, web_dir=None, clock=clock))
    assert client2.get("/api/today", headers={"Authorization": "Bearer nope"}).status_code == 403


def test_pair_code_single_use_and_expires(store, clock):
    auth = Auth(store, frozenset({"testclient"}))
    code = auth.new_pair_code(clock())
    assert auth.redeem(code, clock()) is not None
    assert auth.redeem(code, clock()) is None
    code2 = auth.new_pair_code(clock())
    clock.advance(minutes=11)
    assert auth.redeem(code2, clock()) is None


def test_full_writing_roundtrip(setup):
    client, _, submitted = setup
    today = client.get("/api/today").json()
    assert today["mode"] == "offers"
    e = client.post("/api/essays", json={"topic_id": today["offers"][0]["id"]}).json()
    r = client.put(f"/api/essays/{e['id']}/draft", json={"text": "Once upon", "rev": 0})
    assert r.json() == {"rev": 1}
    stale = client.put(f"/api/essays/{e['id']}/draft", json={"text": "Once", "rev": 0})
    assert stale.status_code == 409 and stale.json()["server_text"] == "Once upon"
    ok = client.post(f"/api/essays/{e['id']}/minutes",
                     json={"minute": 1, "words": 2, "paste_attempts": 0, "paste_chars": 0})
    assert ok.status_code == 200
    s = client.post(f"/api/essays/{e['id']}/submit")
    assert s.status_code == 202 and submitted == [e["id"]]
    client.post(f"/api/essays/{e['id']}/submit")
    assert submitted == [e["id"]]


def test_bad_payload_422(setup):
    client, _, _ = setup
    assert client.post("/api/essays", json={"topic_id": 5}).status_code == 422
    assert client.post("/api/essays", content=b"not json").status_code == 422


def test_pair_code_is_six_digits_and_works_from_home_screen_app(store, writing, clock):
    auth = Auth(store, frozenset({"testclient"}))
    client = TestClient(build_app(auth, writing, None, web_dir=None, clock=clock))
    code = auth.new_pair_code(clock())
    assert len(code) == 6 and code.isdigit()
    assert client.post("/api/pair", json={"code": "000000" if code != "000000" else "111111"}).status_code == 403
    r = client.post("/api/pair", json={"code": code})
    assert r.status_code == 200
    token = r.json()["token"]
    assert client.get("/api/today", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert client.post("/api/pair", json={"code": code}).status_code == 403  # single use


def test_pair_api_rejects_unknown_ip(store, writing, clock):
    auth = Auth(store, frozenset({"10.0.0.9"}))
    client = TestClient(build_app(auth, writing, None, web_dir=None, clock=clock))
    code = auth.new_pair_code(clock())
    assert client.post("/api/pair", json={"code": code}).status_code == 403


def test_too_many_wrong_codes_void_outstanding_codes(store, clock):
    auth = Auth(store, frozenset({"testclient"}))
    code = auth.new_pair_code(clock())
    wrong = [f"{i:06d}" for i in range(20) if f"{i:06d}" != code][:10]
    for w in wrong:
        assert auth.redeem(w, clock()) is None
    assert auth.redeem(code, clock()) is None       # guessing burned the real code too
    fresh = auth.new_pair_code(clock())
    assert auth.redeem(fresh, clock()) is not None  # a new /pair starts over
