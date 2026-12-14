# Between The Lines

> Ever stared at "k." for twenty minutes?

![Between The Lines with the Bestie co-pilot](docs/screenshot.png)

Upload a text conversation and a co-pilot (an alien, your best friend, and more) reads the tone, timing and energy that texting hides, then tells you what's going on and what to do next.

**Chats are deleted automatically after each session.**

## What's new in v4

- **A page per co-pilot.** Vela keeps the space theme. Bestie gets a candy-pink "sweet love" page with upbeat stats, Jamal a black-and-white edgy page with a "CALLED IT" stamp, Maria a bright vanilla page, and Patrick a pencil sketch on ruled paper that shows You and Them side by side and reports only the raw data.
- **Chat first.** The conversation is the first thing on the page, with the co-pilot's short take and the Ask box stacked beside it, then the numbers.
- **Hover to explain.** Hover (or tap) any number or chart and the co-pilot explains what it means, in its own voice.
- **Store-style layout.** A header with a search-style Ask bar, a category strip for jumping around, sample chats shown as deal cards, stat tiles that read like price tags, and a full footer. On phones the co-pilot's take comes first.
- **Header tucks away.** After you scroll, the header slides up and a small Menu button brings it back.
- **Red-flag verdict.** If the other person sends 3 or more insults or "shut up"s, every co-pilot drops the cheerful tone, says it plainly, and points to support.
- **Smarter warmth and short chats.** Insults and pressure words now count against warmth, and chats that cover less than 2 hours get a snapshot instead of a made-up trend.
- **Sayings.** Jamal now drops classic sayings ("God don't like ugly", "every shut eye ain't sleep", "closed mouth don't get fed"), and Maria has wholesome exclamations ("Holy cow!", "Hold your horses!", "Aw, fiddlesticks"). Both stay serious on red-flag chats.
- **Feels like a real conversation.** "▶ Replay it" plays the chat back with typing bubbles, "…typing, stops, typing again" moments and time skips ("⏩ 2.1 h later"). Long gaps say "Left on read for 2.1 h", and your last message shows Delivered or Read.
- **Drafts and playing it cool.** In Live chat and the Live room, typing something and deleting it shows up as a ghost bubble ("typed 21 characters… then deleted it"), and messages show "⏳ waited 45s before typing" and "✍️ typed for 12s". Deleted drafts are shown but never scored.
- **Audience interaction.** The Live room shows who's typing in real time, the audience can react (🚩 💚 👀 😂 🔥) with emoji floating over the chat, and "📽 Audience view" turns the page into a projector screen.
- **Chat stats on the chat.** Messages, typical reply time, longest time left on read, deleted drafts and "played it cool" counts for each side.
- **Bestie, CEO energy.** Bestie now talks like an over-caffeinated LinkedIn hype girl ("Time to circle back 💪", "Growth opportunity!").
- **Nerd page.** A built-in page that explains every formula, threshold and rule, plus the raw numbers for the chat on screen.

## What's new in v3

- **A real backend.** FastAPI server with an API for the AI, SQLite storage that encrypts chats and deletes them on its own, and a live room over WebSockets.
- **Upload comes first.** Uploading a `.txt` chat export is the main way in, with drag and drop. Screenshots, live chat, metadata and samples sit beside it.
- **Pace check.** A chart of every reply over time that finds the moment someone slowed down or sped up, and marks it in the chat.
- **Live room for the audience.** Two groupmates text each other from their own phones while everyone else watches the numbers update in real time.
- **Run the AI locally.** Use Ollama, LM Studio or llama.cpp on your own computer instead of a cloud API.

## Quick start

```bash
./run.sh            # macOS / Linux
run.bat             # Windows
```

Then open **http://localhost:8000**. With no AI configured, the co-pilot answers from the numbers. To turn on AI, copy `.env.example` to `.env` and pick a provider (below).

Run the tests:

```bash
pip install -r requirements.txt
python -m pytest
```

## Ways to add a conversation

| Way | How | Notes |
|---|---|---|
| **Text file (main)** | Drop a `.txt` export on the page | WhatsApp: chat → ⋮ → More → Export chat → Without media. Also reads `[YYYY-MM-DD HH:MM] Name: text`. Try `samples/sample-slow-fade.txt` or `samples/sample-new-crush.txt`. |
| **Screenshots** | Upload 1–4 images | Needs a vision-capable model (Claude, or a local vision model like `llama3.2-vision`). |
| **Live chat** | Type both sides on one screen | Pick how long each reply took. |
| **Live room** | Two phones + an audience | See "Live room" below. |
| **Metadata** | CSV or JSON of timestamps, sender and counts | For people who don't want to share the words at all. Template in the app. |
| **Samples** | Four fictional chats | For demos. |

## Turning on the AI

Set `BTL_LLM_PROVIDER` in `.env`:

| Provider | Where it runs | Setup |
|---|---|---|
| `none` (default) | Nowhere: answers come from the numbers | Nothing to install |
| `ollama` | **Your own computer** | Install [Ollama](https://ollama.com), run `ollama pull llama3.1`, set `BTL_LLM_PROVIDER=ollama` |
| `openai` | **Your own computer** | Any OpenAI-compatible local server: LM Studio, llama.cpp `llama-server`, vLLM, Jan. Set `BTL_LLM_URL` and `BTL_MODEL` |
| `anthropic` | Anthropic's cloud | Set `ANTHROPIC_API_KEY` and, if you like, `BTL_MODEL` |
| `gemini` | Google's cloud | Get a key at aistudio.google.com, set `GEMINI_API_KEY` and, if you like, `BTL_MODEL` (default `gemini-flash-latest`). Reads screenshots too. |

The server only ever sends the model "You" and "Them", never real names. More detail is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#running-the-ai-locally).

## Privacy: how chats get deleted

1. **Uploads are parsed, not stored.** `POST /api/upload` reads the file and hands the messages back. The page swaps names for "You" and "Them" before anything is saved.
2. **Saved chats are encrypted.** Each conversation in SQLite is encrypted with a key built from the server's secret *and* the visitor's session token. The database file alone can't be read.
3. **Sessions end on their own:**
   - when you close the tab (the page sends an end signal),
   - after 60 idle minutes (`BTL_TTL_MINUTES`),
   - after 24 hours no matter what (`BTL_MAX_HOURS`),
   - and when the server restarts, unless you set `BTL_SECRET`.
4. **Deletes really delete.** SQLite runs with `secure_delete` (deleted rows are overwritten) and an in-memory journal. A cleanup job runs every minute. Set `BTL_DB_PATH=:memory:` to never write to disk at all.
5. **The live room is never stored.** It lives in server memory and is wiped when the last person leaves.

## Live room (audience demo)

1. Start the server on a laptop connected to the projector: `./run.sh`.
2. Find the laptop's local IP address (for example `192.168.1.20`). Groupmates on the same Wi-Fi open `http://192.168.1.20:8000`, go to **Live room**, and tap **Join as Person A** or **Join as Person B**.
3. The projector shows the same page on **Just watch**. Every message updates the verdict, stat tiles, pace chart and co-pilot notes live.
4. Tap **End session** when you're done. The chat is deleted.

> To reach phones on other networks, run a tunnel such as `cloudflared tunnel --url http://localhost:8000` or `ngrok http 8000`.

## API

| Method | Path | What it does |
|---|---|---|
| GET | `/api/health` | Server status and which AI is on |
| POST | `/api/session` | Start a session → `{session_id, token, ttl_minutes}` |
| DELETE / POST | `/api/session`, `/api/session/end` | End a session and delete its data |
| POST | `/api/upload` | Parse a chat export (multipart `file`) |
| PUT | `/api/conversation` | Save the anonymized conversation (encrypted) |
| GET | `/api/analysis` | Metrics, changes, pace and verdict |
| POST | `/api/ask` | Ask the co-pilot `{question, persona, context, history}` |
| POST | `/api/decode` | Decode one message `{index, persona}` |
| POST | `/api/screenshots` | Read screenshots into messages (vision model) |
| WS | `/ws/room` | Live room: `{type:"msg", side:"A", x}` · `{type:"reset"}` |

Every `/api` call except `health` and `session` needs `Authorization: Bearer <token>`.

## Project structure

```
between-the-lines-v3/
├── server/
│   ├── app.py        # FastAPI routes, live room, cleanup job
│   ├── analysis.py   # chat parsing, metrics, pace check, verdict
│   ├── store.py      # SQLite sessions + encryption + auto-delete
│   ├── llm.py        # Claude / Ollama / OpenAI-compatible / none
│   └── prompts.py    # co-pilot voices and prompts
├── web/index.html    # the whole front end (also works as a Claude artifact)
├── tests/            # pytest suite (API, privacy, deletion, live room)
├── samples/          # a fictional chat export to try
├── docs/ARCHITECTURE.md
├── .env.example · run.sh · run.bat · Dockerfile · requirements.txt
```

## The pitch

| # | Question | Answer |
|---|---|---|
| 1 | What can you show off? | A live test run: upload a chat, then two groupmates text each other while the audience watches the analysis update. |
| 2 | What can you visualize? | A co-pilot reading your texts, a pace chart that marks where someone slowed down, stat tiles and a verdict. |
| 3 | What problem are we solving? | Texts lose tone, expressions, pauses and energy. Analyzing timing and habits gets some of that back. |
| 4 | What does it do? | Analyzes exported chats, screenshots or metadata, or lets you create a conversation and interprets it. |
| 5 | Who does it help? | People who have a hard time reading text conversations on their own. |
| 6 | What makes it unique? | A sillier spin on a known idea: pick an alien, a best friend and more as your co-pilot. |
| 7 | How do we catch attention? | Pretty, playful visuals and a live demo the audience can watch. |
| 8 | How do we connect with the audience? | Everyone texts, and almost everyone has misread a text. |
| 9 | Next steps? | Refining the actual project itself. |
| 10 | How can it grow? | Eat its vegetables and drink lots of milk. |

## Disclaimer

The co-pilot reads patterns, not minds. Texting habits are clues, not proof of how someone feels. Please don't commit real conversations to this repo.

## License

[MIT](LICENSE)
