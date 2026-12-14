import sqlite3, time
import pytest
from fastapi.testclient import TestClient
from server.app import create_app
from server.store import SessionStore
from server.llm import LLM
from server import analysis

CHAT = "\n".join(
    [f"[2026-09-{d:02d} 1{h}:0{h}] Maya: hey how was your day? love it!" for d in range(1, 15) for h in (1,)] +
    [f"[2026-09-{d:02d} 1{h}:1{h}] Jordan: haha amazing, tell me everything!" for d in range(1, 8) for h in (1,)] +
    [f"[2026-09-{d:02d} 1{h+5}:5{h}] Jordan: ok" for d in range(8, 15) for h in (1,)])


class FakeLLM(LLM):
    def __init__(self, vision=True):
        super().__init__(provider="anthropic", model="fake", vision=vision)
        self.calls = []
    async def chat(self, system, turns, images=None, max_tokens=700):
        self.calls.append((system, turns, images))
        if images:
            return '{"messages":[{"side":"left","text":"hi there","datetime":null},{"side":"right","text":"hey!","datetime":null}]}'
        return "**Fake answer.**"


@pytest.fixture
def setup(tmp_path):
    store = SessionStore(str(tmp_path / "t.sqlite3"), ttl_minutes=60)
    llm = FakeLLM()
    client = TestClient(create_app(store=store, llm=llm))
    return client, store, llm, tmp_path


def session(client):
    s = client.post("/api/session").json()
    return s, {"Authorization": "Bearer " + s["token"]}


def anon(msgs, me="Maya"):
    return [{"t": m["t"], "s": "You" if m["s"] == me else "Them", "x": m["x"]} for m in msgs]


def test_health(setup):
    c, *_ = setup
    j = c.get("/api/health").json()
    assert j["ok"] and j["llm"]["vision"] is True


def test_parse_whatsapp_and_iso():
    msgs = analysis.parse_chat("9/3/26, 7:42 PM - Maya: hi\n[2026-09-03 19:50] Jordan: yo\ncontinued line")
    assert [m["s"] for m in msgs] == ["Maya", "Jordan"] and msgs[1]["x"].endswith("continued line")


def test_upload_parse_only_does_not_store(setup):
    c, store, *_ = setup
    s, h = session(c)
    r = c.post("/api/upload", files={"file": ("chat.txt", CHAT.encode(), "text/plain")}, headers=h).json()
    assert r["count"] == len(analysis.parse_chat(CHAT))
    assert store.load_conversation(s["token"]) == []          # nothing saved until the page sends the anonymized copy


def test_conversation_is_encrypted_and_names_are_gone(setup):
    c, store, _, tmp = setup
    s, h = session(c)
    msgs = analysis.parse_chat(CHAT)
    assert c.put("/api/conversation", json={"messages": anon(msgs)}, headers=h).status_code == 200
    raw = sqlite3.connect(str(tmp / "t.sqlite3")).execute("SELECT blob FROM conversations").fetchone()[0]
    assert b"tell me everything" not in raw and b"Maya" not in raw
    a = c.get("/api/analysis", headers=h).json()
    assert a["enough"] and set(a["people"]) == {"You", "Them"}
    assert a["pace"]["Them"]["kind"] == "slowed"


def test_ask_and_decode_send_no_names(setup):
    c, _, llm, _ = setup
    s, h = session(c)
    c.put("/api/conversation", json={"messages": anon(analysis.parse_chat(CHAT))}, headers=h)
    assert c.post("/api/ask", json={"question": "Are they mad?", "persona": "jamal"}, headers=h).json()["answer"] == "**Fake answer.**"
    assert c.post("/api/decode", json={"index": 3}, headers=h).json()["answer"]
    sent = str(llm.calls)
    assert "Maya" not in sent and "Jordan" not in sent and "Jamal" in sent


def test_fallback_without_llm(tmp_path):
    c = TestClient(create_app(store=SessionStore(":memory:"), llm=LLM("none")))
    s, h = session(c)
    c.put("/api/conversation", json={"messages": anon(analysis.parse_chat(CHAT))}, headers=h)
    j = c.post("/api/ask", json={"question": "Has something changed?"}, headers=h).json()
    assert j["provider"] == "none" and "What I saw" in j["answer"]


def test_end_session_deletes_everything(setup):
    c, store, *_ = setup
    s, h = session(c)
    c.put("/api/conversation", json={"messages": [{"t": 1, "s": "You", "x": "hi"}]}, headers=h)
    assert c.post("/api/session/end", json={"token": s["token"]}).json()["deleted"]
    assert store.count() == 0
    assert store.db.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 0
    assert c.get("/api/analysis", headers=h).status_code == 401


def test_sessions_expire_and_are_purged(tmp_path):
    store = SessionStore(":memory:", ttl_minutes=1)
    s = store.create()
    store.save_conversation(s["token"], [{"t": 1, "s": "You", "x": "secret"}])
    assert store.purge(now=time.time() + 30) == 0
    assert store.purge(now=time.time() + 120) == 1
    assert store.count() == 0 and store.load_conversation(s["token"]) is None


def test_restart_without_secret_makes_old_data_unreadable(tmp_path):
    p = str(tmp_path / "r.sqlite3")
    a = SessionStore(p); s = a.create(); a.save_conversation(s["token"], [{"t": 1, "s": "You", "x": "hi"}])
    b = SessionStore(p)  # new random secret
    assert b.load_conversation(s["token"]) == []


def test_screenshots(setup):
    c, *_ = setup
    s, h = session(c)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
    r = c.post("/api/screenshots", files=[("files", ("a.png", png, "image/png"))], headers=h).json()
    assert [m["side"] for m in r["messages"]] == ["left", "right"]


def test_live_room_broadcasts_and_forgets(setup):
    c, *_ = setup
    with c.websocket_connect("/ws/room") as a, c.websocket_connect("/ws/room") as b:
        a.receive_json(); a.receive_json(); b.receive_json()
        a.send_json({"type": "msg", "side": "A", "x": "hello audience"})
        for ws in (a, b):
            st = ws.receive_json()
            while not st["msgs"]:
                st = ws.receive_json()
            assert st["msgs"][-1]["x"] == "hello audience"
    with c.websocket_connect("/ws/room") as d:
        assert d.receive_json()["msgs"] == []          # everyone left, so the chat was deleted


def test_requires_token(setup):
    c, *_ = setup
    assert c.get("/api/analysis").status_code == 401
    assert c.get("/api/analysis", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_gemini_provider_uses_openai_compatible_endpoint(monkeypatch):
    import asyncio, httpx
    from server.llm import LLM
    seen = {}
    async def fake_post(self, url, headers=None, json=None):
        seen.update(url=url, headers=headers, json=json)
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi from gemini"}}]}, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    llm = LLM("gemini", api_key="k")
    out = asyncio.run(llm.chat("sys", [{"role": "user", "content": "q"}], images=[("image/png", b"x")]))
    assert out == "hi from gemini" and llm.info()["vision"]
    assert seen["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert seen["headers"]["Authorization"] == "Bearer k" and seen["json"]["model"] == "gemini-flash-latest"


def test_live_room_typing_drafts_and_reactions(setup):
    c, *_ = setup
    with c.websocket_connect("/ws/room") as a, c.websocket_connect("/ws/room") as b:
        a.receive_json(); a.receive_json(); b.receive_json()

        def next_of(ws, kind):
            while True:
                m = ws.receive_json()
                if m["type"] == kind:
                    return m

        a.send_json({"type": "typing", "side": "A", "on": True})
        assert next_of(b, "typing") == {"type": "typing", "side": "A", "on": True}
        a.send_json({"type": "deleted", "side": "A", "chars": 23})
        st = next_of(b, "state")
        assert st["msgs"][-1]["deleted"] is True and st["msgs"][-1]["chars"] == 23
        a.send_json({"type": "msg", "side": "A", "x": "hey", "draft_ms": 9000, "wait_ms": 45000})
        st = next_of(b, "state")
        assert st["msgs"][-1]["draft_ms"] == 9000 and st["msgs"][-1]["wait_ms"] == 45000
        b.send_json({"type": "react", "e": "🚩"})
        r = next_of(a, "react")
        assert r["counts"] == {"🚩": 1}
        b.send_json({"type": "react", "e": "not-an-emoji"})       # ignored
        b.send_json({"type": "reset"})
        assert next_of(a, "state")["reacts"] == {}
