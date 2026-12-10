# voice-receptionist

A phone AI agent for a small business. It answers calls, answers FAQs, checks availability, books appointments, takes messages, and hands off to a person when it should.

**Demo call:** `docs/demo.mp3` (placeholder, not recorded yet; see [docs/README.md](docs/README.md))

## Architecture

```mermaid
flowchart LR
    Caller((Caller)) <--> Twilio[Twilio Voice]
    Twilio -- "POST /twilio/voice (signed)" --> API[FastAPI]
    Twilio <-- "Media Stream WebSocket<br/>8 kHz mu-law" --> Session[CallSession<br/>barge-in, timeouts]
    Session -- audio --> STT[STT: Deepgram]
    STT -- "interim + final text" --> Session
    Session --> Agent[Agent]
    Agent <--> LLM[OpenAI-compatible LLM]
    Agent --> Tools[Validated tools]
    Tools --> Rules[config/business.yaml<br/>+ booking rules]
    Tools --> DB[(Postgres)]
    Agent -- sentence by sentence --> TTS[TTS: ElevenLabs / OpenAI]
    TTS -- audio --> Session
    Session -- "REST: Dial handoff number" --> Twilio
    Dashboard[React dashboard] -- "/api (bearer token)" --> API --> DB
    Sim[Simulator + eval] --> Agent
```

The phone server, the simulator and the eval all drive the same `Agent` class.

| Path | What it does |
|---|---|
| `voice/agent.py` | Conversation loop, tool calling, fallback to a human |
| `voice/tools.py` | The five tools and their argument validation |
| `voice/scheduling.py` | Availability and booking rules |
| `voice/telephony/` | Twilio signature check, media stream, barge-in, transfer |
| `voice/speech/` | STT and TTS interfaces and providers |
| `dashboard/` | Calls, transcripts, outcomes, latency per turn |
| `evals/` | 20 scripted caller scenarios |

### How it stays honest

- The model never decides what is free. `check_availability` computes slots from `business.yaml` and existing bookings, and `create_booking` re-checks them.
- A database primary key on (slot, seat) makes double booking impossible, even with two calls at once.
- Every tool argument is validated with Pydantic. Bad input returns an error the model has to deal with.
- The call outcome shown in the dashboard is derived from saved records, not from what the model said.

### Latency and failure handling

| Situation | Behaviour |
|---|---|
| Caller is speaking | Audio streams to STT continuously |
| Model is generating | Each finished sentence goes to TTS immediately |
| Caller talks over the agent | Reply is cancelled and Twilio's audio buffer cleared (barge-in) |
| Model stalls longer than `LLM_TIMEOUT_S`, or errors | "Sorry, let me connect you to someone." then transfer |
| Speech confidence below `STT_MIN_CONFIDENCE` | Asks to repeat; transfers after `MAX_LOW_CONFIDENCE` in a row |
| STT or TTS fails | Transfers, using Twilio's built-in voice |

The dashboard records, per reply: model first token, first audio sent, and total time. These start when the final transcript arrives, so they **exclude** the STT silence detection (about 300 ms) and network time to the caller.

## Try it with no keys

Requires Python 3.11 or newer.

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\Activate.ps1
```

```powershell
pip install -e ".[dev]"
```

```powershell
python -m voice.simulate --offline
```

`--offline` uses a tiny keyword-based stand-in that only handles opening hours and transfers. On macOS or Linux, activate with `source .venv/bin/activate`.

## Simulator with a real model

Copy the example env file and set `LLM_API_KEY`:

```powershell
Copy-Item .env.example .env
```

```powershell
python -m voice.simulate
```

To test with audio (16-bit PCM WAV, needs `DEEPGRAM_API_KEY`):

```powershell
python -m voice.simulate --wav question.wav
```

Local runs store data in `receptionist.db` (SQLite). To use another model server, set `LLM_BASE_URL` and `LLM_MODEL`; it must support streaming tool calls.

## Run the full stack

1. Create `.env` from `.env.example` and fill in the keys, `DASHBOARD_TOKEN` and `POSTGRES_PASSWORD`.
2. Edit `config/business.yaml`. Set `handoff_phone` to a real number.
3. Start it:

```powershell
docker compose up --build
```

The dashboard is at http://localhost:8000. Sign in with your `DASHBOARD_TOKEN`.

## Connect a phone number (Twilio + tunnel)

1. In the [Twilio console](https://console.twilio.com), buy a number with Voice capability.
2. Put `TWILIO_ACCOUNT_SID` and `TWILIO_AUTH_TOKEN` in `.env`.
3. Open a tunnel to port 8000. With Cloudflare:

```powershell
cloudflared tunnel --url http://localhost:8000
```

Or with ngrok:

```powershell
ngrok http 8000
```

4. Set `PUBLIC_URL` in `.env` to the `https://...` address the tunnel printed (no trailing slash).
5. Recreate the app so it reads the new value:

```powershell
docker compose up -d --force-recreate app
```

6. In Twilio, open your number and set **A call comes in** to **Webhook**, `https://YOUR-TUNNEL/twilio/voice`, method **HTTP POST**.
7. Call the number.

If the call drops at once, check `docker compose logs app`. A `403` means `PUBLIC_URL` does not exactly match the URL configured in Twilio, or the auth token is wrong. Trial Twilio accounts can only dial verified numbers, which affects transfers.

## Swapping providers

| Setting | Options |
|---|---|
| `STT_PROVIDER` | `deepgram` |
| `TTS_PROVIDER` | `elevenlabs`, `openai` |
| `LLM_BASE_URL`, `LLM_MODEL` | Any OpenAI-compatible API |

To add a provider, implement `STT` or `TTS` from `voice/speech/base.py` (audio is 8 kHz mu-law) and register it in `voice/speech/factory.py`.

## Tests and eval

```powershell
pytest
```

Run the 20 scenarios against your real model (costs a little):

```powershell
python -m evals.run
```

Or with a scripted model, free and deterministic:

```powershell
python -m evals.run --offline
```

The offline run checks the pipeline, tool validation and outcomes. It says **nothing about how well a model behaves**; for that, run it without `--offline`, and compare results before and after any prompt or model change. Checks cover the call outcome, which tools were called, and exactly which bookings were saved. They do not grade the wording of replies.

Scenarios include an angry caller, a Spanish speaker, an off-topic question, a prompt-injection attempt, unintelligible audio and "I want to speak to a human".

## Cost per minute (estimate)

> **This is an estimate**, computed from the price constants in [config/pricing.yaml](config/pricing.yaml). Those are not live prices. Check each provider's pricing page.

| Component (USD per call minute) | Deepgram + ElevenLabs | Deepgram + OpenAI TTS |
|---|---|---|
| Twilio (inbound + Media Streams) | 0.0125 | 0.0125 |
| Speech-to-text | 0.0077 | 0.0077 |
| Text-to-speech | 0.0225 | 0.0067 |
| LLM (gpt-4o-mini) | 0.0018 | 0.0018 |
| **Estimated total** | **0.0445** | **0.0288** |

Assumes the agent speaks 450 characters and makes 7 model requests per minute. Excludes hosting, number rental and the cost of the transferred call leg. Recalculate after editing prices:

```powershell
python -m voice.costs
```

## Before using it with real customers

- **Privacy:** transcripts and phone numbers are stored with no expiry. Tell callers they are talking to an AI, and set a retention policy that fits your local law.
- **Security:** keep `.env` out of git (it is in `.gitignore`). The webhook checks Twilio's signature, the media socket needs a short-lived token, and the dashboard needs `DASHBOARD_TOKEN`.
- **Spam:** there is no rate limit on incoming calls. Set spending alerts in Twilio and your AI providers.
- **Database:** tables are created automatically and there are no migrations. Add Alembic before changing the schema on data you care about.
- **Bookings:** one shared diary with a `capacity` setting; no per-staff calendars, cancellations or calendar sync.

## Developing the dashboard

With the API running on port 8000:

```powershell
npm --prefix dashboard install
```

```powershell
npm --prefix dashboard run dev
```
