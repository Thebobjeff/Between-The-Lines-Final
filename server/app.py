"""Between The Lines server: FastAPI + SQLite + a pluggable LLM.

Run:  uvicorn server.app:app --reload   then open http://localhost:8000
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI, File, Header, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import analysis, prompts
import httpx

log = logging.getLogger("btl")


def llm_error(e: Exception) -> str:
    """A short, key-free reason an AI call failed, also written to the server log."""
    if isinstance(e, httpx.HTTPStatusError):
        try:
            err = e.response.json().get("error", {})
            detail = err.get("message", "") if isinstance(err, dict) else str(err)
        except Exception:
            detail = e.response.text[:200]
        msg = f"error {e.response.status_code}: {detail}"
    elif isinstance(e, httpx.TimeoutException):
        msg = "the AI took too long to answer"
    else:
        msg = type(e).__name__ + (f": {e}" if str(e) else "")
    log.warning("LLM call failed: %s", msg)
    print("LLM call failed:", msg, flush=True)
    return msg[:240]
from .llm import LLM, llm_from_env
from .store import SessionStore, store_from_env

WEB = Path(__file__).resolve().parent.parent / "web"
MAX_UPLOAD = 2_000_000          # bytes for a chat export
MAX_IMAGE = 8_000_000           # bytes per screenshot
ROOM_STALE_MS = 3 * 3600 * 1000


# ---------------------------------------------------------------- request bodies

class Msg(BaseModel):
    t: float
    s: str = Field(max_length=40)
    x: str = Field("", max_length=1000)
    words: int | None = None
    emoji: int | None = None
    question: bool | None = None
    meta: bool = False

class Conversation(BaseModel):
    messages: list[Msg] = Field(max_length=5000)
    source: str | None = None

class Ask(BaseModel):
    question: str = Field(max_length=500)
    persona: str = "vela"
    context: str | None = Field(None, max_length=300)
    history: list[dict] = Field(default_factory=list, max_length=12)

class Decode(BaseModel):
    index: int
    persona: str = "vela"
    context: str | None = Field(None, max_length=300)


# ---------------------------------------------------------------- live room
REACTIONS = {"🚩", "💚", "👀", "😂", "🔥"}


def _ms(v) -> int:
    try:
        return max(0, min(3_600_000, int(v or 0)))
    except (TypeError, ValueError):
        return 0


class Room:
    """Two groupmates text; everyone connected sees the state. Kept in memory only:
    when the last person leaves, the conversation is gone."""

    def __init__(self):
        self.msgs: list[dict] = []
        self.reacts: dict[str, int] = {}
        self.clients: set[WebSocket] = set()

    def state(self) -> str:
        return json.dumps({"type": "state", "msgs": self.msgs, "reacts": self.reacts, "viewers": len(self.clients)})

    def clear(self):
        self.msgs.clear()
        self.reacts.clear()

    async def broadcast(self, text: str | None = None):
        dead = []
        text = text or self.state()
        for ws in self.clients:
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


def create_app(store: SessionStore | None = None, llm: LLM | None = None, purge_every: float = 60) -> FastAPI:
    store = store or store_from_env()
    llm = llm or llm_from_env()
    room = Room()

    @asynccontextmanager
    async def lifespan(app):
        async def janitor():
            while True:
                await asyncio.sleep(purge_every)
                store.purge()
                if room.msgs and not room.clients and time.time() * 1000 - room.msgs[-1]["t"] > ROOM_STALE_MS:
                    room.clear()
        task = asyncio.create_task(janitor())
        yield
        task.cancel()

    app = FastAPI(title="Between The Lines", lifespan=lifespan)
    app.state.store, app.state.llm, app.state.room = store, llm, room

    def token_of(authorization: str | None) -> str:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(401, "Missing session token")
        return authorization[7:]

    def conversation(authorization: str | None) -> list[dict]:
        msgs = store.load_conversation(token_of(authorization))
        if msgs is None:
            raise HTTPException(401, "Session expired. Reload the page to start a new one.")
        return msgs

    # ------------------------------------------------------------ basics
    @app.get("/api/health")
    def health():
        return {"ok": True, "llm": llm.info(), "ttl_minutes": round(store.ttl / 60)}

    @app.get("/api/llm-check")
    async def llm_check():
        """Sends a tiny test message to the AI and reports whether it answered. Open it in a browser."""
        if not llm.enabled:
            return {"ok": False, "llm": llm.info(), "error": "No AI provider set. Add BTL_LLM_PROVIDER and a key."}
        try:
            text = await llm.chat("Reply with one word.", [{"role": "user", "content": "Say ok."}], max_tokens=5)
            return {"ok": bool(text), "llm": llm.info(), "reply": (text or "")[:40]}
        except Exception as e:
            return {"ok": False, "llm": llm.info(), "error": llm_error(e)}

    @app.post("/api/session")
    def new_session():
        return store.create()

    @app.delete("/api/session")
    def end_session(authorization: str | None = Header(None)):
        return {"deleted": store.end(token_of(authorization))}

    @app.post("/api/session/end")          # navigator.sendBeacon can't send headers, so the token rides in the body
    async def end_session_beacon(request: Request):
        try:
            token = json.loads(await request.body() or b"{}").get("token")
        except ValueError:
            token = None
        return {"deleted": bool(token) and store.end(token)}

    # ------------------------------------------------------------ chats in
    @app.post("/api/upload")
    async def upload(file: UploadFile = File(...), authorization: str | None = Header(None)):
        token_of(authorization)
        raw = await file.read(MAX_UPLOAD + 1)
        if len(raw) > MAX_UPLOAD:
            raise HTTPException(413, "That file is too big (2 MB max).")
        msgs = analysis.parse_chat(raw.decode("utf-8", errors="replace"))
        if not msgs:
            raise HTTPException(422, "No messages found. Is this a chat export?")
        # Parse only. The page swaps names for You/Them and then saves the anonymized copy with PUT /api/conversation.
        return {"messages": msgs, "count": len(msgs)}



    @app.put("/api/conversation")
    def save(conv: Conversation, authorization: str | None = Header(None)):
        msgs = []
        for m in conv.messages:
            d = {"t": m.t, "s": m.s if m.s in ("You", "Them") else ("Them" if m.s != "You" else "You"), "x": m.x}
            if m.meta:   # metadata-only messages keep their counts
                d.update({k: v for k, v in (("words", m.words), ("emoji", m.emoji), ("question", m.question)) if v is not None})
            msgs.append(d)
        if not store.save_conversation(token_of(authorization), msgs, conv.source):
            raise HTTPException(401, "Session expired.")
        return {"saved": len(msgs)}

    @app.get("/api/analysis")
    def get_analysis(authorization: str | None = Header(None)):
        r = analysis.analyze(conversation(authorization))
        r.pop("messages", None)
        return r

    @app.post("/api/screenshots")
    async def screenshots(files: list[UploadFile] = File(...), authorization: str | None = Header(None)):
        token_of(authorization)
        if not llm.info()["vision"]:
            raise HTTPException(501, "Screenshot reading needs a vision model. See the README.")
        images = []
        for f in files[:4]:
            b = await f.read(MAX_IMAGE + 1)
            if len(b) > MAX_IMAGE or f.content_type not in ("image/png", "image/jpeg", "image/webp"):
                raise HTTPException(415, "Use PNG, JPEG or WebP screenshots under 8 MB.")
            images.append((f.content_type, b))
        text = await llm.chat("You transcribe chat screenshots into JSON.",
                              [{"role": "user", "content": prompts.SCREENSHOT_PROMPT.replace("{today}", date.today().isoformat())}],
                              images=images, max_tokens=4000)
        match = re.search(r"\{.*\}", text or "", re.S)
        try:
            data = json.loads(match.group(0)) if match else {}
        except ValueError:
            data = {}
        return {"messages": data.get("messages", [])}

    # ------------------------------------------------------------ the co-pilot

    @app.post("/api/ask")
    async def ask(body: Ask, authorization: str | None = Header(None)):
        r = analysis.analyze(conversation(authorization))
        if not r["messages"]:
            raise HTTPException(400, "Add a conversation first.")
        data = prompts.ask_context(analysis.summary_text(r), analysis.transcript(r["messages"]), body.context)
        hist = [{"role": h.get("role"), "content": str(h.get("content", ""))[:2000]} for h in body.history
                if h.get("role") in ("user", "assistant")]
        turns = [{"role": "user", "content": f"{data}\n\n{prompts.ask_format(body.persona)}"},
                 {"role": "assistant", "content": "Got it. What would you like to know?"}] + hist + \
                [{"role": "user", "content": body.question}]
        why = None
        try:
            answer = await llm.chat(prompts.ask_system(body.persona), turns)
        except Exception as e:
            answer, why = None, llm_error(e)
        if answer:
            return {"answer": answer, "provider": llm.provider}
        out = fallback_answer(r, body.question)
        if why:
            out = out.replace("*Answer built from the numbers. Turn on an LLM provider for a fuller reading.*",
                              f"*{llm.info()['label']} didn't answer ({why}). This answer is built from the numbers.*")
        return {"answer": out, "provider": "none", "error": why}


    @app.post("/api/decode")
    async def decode(body: Decode, authorization: str | None = Header(None)):
        r = analysis.analyze(conversation(authorization))
        msgs = r["messages"]
        if not 0 <= body.index < len(msgs):
            raise HTTPException(404, "No such message.")
        m = msgs[body.index]
        before = analysis.transcript(msgs[max(0, body.index - 10):body.index], limit=10)
        prompt = (f"{'Context: ' + body.context + chr(10) if body.context else ''}Messages before it:\n{before or '(none)'}\n"
                  f"THE MESSAGE: {analysis.transcript([m], limit=1)}\n"
                  "In at most 2 short sentences: what it really means, with the evidence (timing, length, wording).")
        try:
            answer = await llm.chat(prompts.ask_system(body.persona), [{"role": "user", "content": prompt}], max_tokens=200)
        except Exception as e:
            answer = None
            llm_error(e)
        return {"answer": answer or quick_decode(m, r)}

    # ------------------------------------------------------------ live room
    @app.websocket("/ws/room")
    async def ws_room(ws: WebSocket):
        await ws.accept()
        room.clients.add(ws)
        try:
            await ws.send_text(room.state())
            await room.broadcast()
            while True:
                try:
                    d = json.loads(await ws.receive_text())
                except ValueError:
                    continue
                kind, side = d.get("type"), d.get("side")
                if kind == "msg" and side in ("A", "B") and str(d.get("x", "")).strip():
                    room.msgs.append({"t": int(time.time() * 1000), "side": side, "x": str(d["x"])[:500],
                                      "draft_ms": _ms(d.get("draft_ms")), "wait_ms": _ms(d.get("wait_ms"))})
                    del room.msgs[:-400]
                    await room.broadcast()
                elif kind == "deleted" and side in ("A", "B"):        # typed something, then deleted it
                    room.msgs.append({"t": int(time.time() * 1000), "side": side, "x": "", "deleted": True,
                                      "chars": max(0, min(2000, int(d.get("chars") or 0)))})
                    del room.msgs[:-400]
                    await room.broadcast()
                elif kind == "typing" and side in ("A", "B"):
                    await room.broadcast(json.dumps({"type": "typing", "side": side, "on": bool(d.get("on"))}))
                elif kind == "react" and d.get("e") in REACTIONS:
                    room.reacts[d["e"]] = room.reacts.get(d["e"], 0) + 1
                    await room.broadcast(json.dumps({"type": "react", "e": d["e"], "counts": room.reacts}))
                elif kind == "reset":
                    room.clear()
                    await room.broadcast()
        except WebSocketDisconnect:
            pass
        finally:
            room.clients.discard(ws)
            if not room.clients:
                room.clear()          # everyone left: the session is over, so the chat is gone
            else:
                await room.broadcast()

    # ------------------------------------------------------------ the web app
    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})

    if WEB.exists():
        app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    return app


# ---------------------------------------------------------------- no-AI answers
def quick_decode(m: dict, r: dict) -> str:
    s = r["whole"].get(m["s"], {})
    bits = []
    if m.get("reply") and s.get("reply_min"):
        ratio = (m["reply"] / analysis.MIN) / max(s["reply_min"], 0.5)
        if ratio >= 4:
            bits.append(f"it took {analysis.fmt_min(m['reply'] / analysis.MIN)}, way slower than usual")
        elif ratio <= 0.5:
            bits.append("it came back fast")
    if m["hedge"]:
        bits.append('the hedging ("maybe", "we\'ll see") means they don\'t want to commit yet')
    if m["dot"]:
        bits.append("a one-word reply with a period reads as annoyed")
    if m["emo"]:
        bits.append("the emoji is real warmth")
    if m["q"]:
        bits.append("the question means they want to keep talking")
    return ("; ".join(bits).capitalize() + ".") if bits else "Neutral. Nothing about its timing, length or tone stands out."


def fallback_answer(r: dict, question: str) -> str:
    v = r["verdict"]["kind"]
    lead = {"fading": "**They're cooling off, but it's fixable.**", "warming": "**They're into this!**",
            "steady": "**Nothing changed. That's just how they text.**", "cold": "**You both cooled off at the same time.**",
            "mixed": "**Mixed signals. Easiest fix: ask them.**", "snapshot": "**Too early to call a trend: here's the snapshot.**", "listening": "**I need 6+ messages from both sides first.**"}[v]
    def show(c, v):
        return analysis.fmt_min(v) if c["what"] == "reply time" else f"{v:.0%}" if c["what"] == "questions" else f"{v:.1f}"
    def word(c):
        if c["what"] == "reply time":
            return "replies got faster" if c["dir"] > 0 else "replies got slower"
        return f"{c['what']} went {'up' if c['dir'] > 0 else 'down'}"
    lines = [f"- {c['who']}: {word(c)} ({show(c, c['then'])} → {show(c, c['now'])})" for c in r["changes"][:3]]
    return f"{lead}\n\n### What I saw\n" + ("\n".join(lines) or "- Same rhythm from start to finish.") + \
           "\n\n*Answer built from the numbers. Turn on an LLM provider for a fuller reading.*"


app = create_app()
