# Architecture and options

## How a request flows

```
Browser (web/index.html)
  │  1. POST /api/session ............ gets a random token (kept in the page only)
  │  2. POST /api/upload ............. server parses the .txt and returns messages (nothing saved)
  │  3. page swaps names → You / Them, computes the stats, draws everything
  │  4. PUT /api/conversation ........ anonymized copy saved, encrypted, in SQLite
  │  5. POST /api/ask, /api/decode ... server builds a name-free prompt → LLM → answer
  │  6. pagehide → /api/session/end .. session and conversation deleted
  ▼
FastAPI server (server/app.py)
  ├── analysis.py  same math as the page: reply times, length, warmth, questions, who texts first, pace
  ├── store.py     SQLite: hashed tokens, encrypted chats, sliding expiry, secure_delete, cleanup every minute
  ├── llm.py       none | anthropic | ollama | openai-compatible
  └── /ws/room     live room kept in memory, wiped when the last person leaves
```

The front end still works on its own (inside Claude, or opened as a file). When it finds the server at `/api/health`, it switches to the server for uploads, AI answers, screenshots and the live room.

## Pace check

For each person, the server and the page take every reply time in order and try every split point. The split where the typical (median) reply time changes the most is the pace change. If replies after that point are at least twice as slow, the person **slowed down**. If they're at least twice as fast, they **sped up**. Otherwise their pace is **steady**. It needs 8 or more replies, and the chart draws a dashed line where the change happened.

## Storing data: the options we looked at

| Option | Privacy | Effort | Good for |
|---|---|---|---|
| **SQLite + encryption + auto-delete** (what we built) | Strong: encrypted rows, hashed tokens, secure delete, expiry | Low: one file, built into Python | Class projects and small deployments |
| **In memory only** (`BTL_DB_PATH=:memory:`) | Strongest: nothing on disk, gone on restart | None | Live demos |
| **Browser only** (no server; IndexedDB or just page memory) | Very strong: the chat never leaves the device | Low, but no server-side AI | The Claude artifact version |
| **Redis with TTL** | Strong: keys expire automatically | Medium: another service to run | Many users at once |
| **SQLCipher** (encrypted SQLite file) | Strong: the whole file is encrypted | Medium: needs a compiled driver | Keeping data longer |
| **Postgres + pgcrypto** | Strong if keys are managed well | High | A real product with accounts |

Whatever the storage, the three rules that matter most are: don't store names, expire everything, and never log message text.

## Running the AI locally

| Tool | What it is | How to use it here |
|---|---|---|
| **Ollama** (recommended) | Free app that downloads and runs open models | `ollama pull llama3.1` → `BTL_LLM_PROVIDER=ollama`. For screenshots: `ollama pull llama3.2-vision`, `BTL_MODEL=llama3.2-vision`, `BTL_VISION=1` |
| **LM Studio** | Desktop app with a model browser and a local server | Load a model, start the server → `BTL_LLM_PROVIDER=openai`, `BTL_LLM_URL=http://localhost:1234`, `BTL_MODEL=<model name>` |
| **llama.cpp** (`llama-server`) | Lightweight C++ runner for GGUF models | `llama-server -m model.gguf --port 8080` → `BTL_LLM_PROVIDER=openai`, `BTL_LLM_URL=http://localhost:8080` |
| **WebLLM** | Runs a small model inside the browser with WebGPU | Not wired in yet: a future option for zero-server privacy |
| **transformers.js** | Small models in the browser | Good next step for real sentiment scores instead of the word list |

Rough hardware guide: a 3–4B model runs on most laptops with 8 GB of RAM. An 8B model wants 16 GB, or a GPU or Apple Silicon. Local models are slower and a little less sharp than Claude, but nothing leaves the computer.

## Security checklist

- [x] Session tokens: 256-bit random, only a SHA-256 hash stored
- [x] Chats encrypted with a key from HKDF(server secret, session id, token)
- [x] Names never reach the AI; only "You" and "Them"
- [x] Idle expiry, a hard max lifetime, deletion on tab close, a cleanup job, secure_delete
- [x] Upload size limits (2 MB chats, 8 MB images)
- [ ] Rate limiting (add `slowapi` before putting it online)
- [ ] HTTPS (use a tunnel or reverse proxy when you share it)
