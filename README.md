# Raashi answer server (cloud version)

Small server for the Raashi voice app. It takes a question and returns a short answer.
Standard library only: nothing to install.

The AI key is never in this code. It is set as an environment variable on the hosting service
(Render "Environment" settings), named RAASHI_AI_API_KEY.

## Settings

- RAASHI_AI_API_KEY (secret, required for real answers). Without it, the server answers with a test message.
- RAASHI_AI_API_URL (optional). Default: Google Gemini OpenAI-compatible chat endpoint.
- RAASHI_AI_MODEL (optional). Default: gemini-3.5-flash-lite.
- RAASHI_APP_SECRET (optional). When set, POST /ask must send the same value in the header X-Raashi-Secret.
- PORT (set by the host). If missing, RAASHI_PORT is used, then 8080.
- RAASHI_HOST (optional). Default 0.0.0.0.

## Run locally

    python3 server.py

## Test

    python3 -I -m unittest discover -s . -p 'test_*.py' -v

## Endpoints

- GET /health returns {"ok": true, "mode": "live" or "placeholder"}. Fast, no AI call.
- POST /ask takes {"question": "..."} and returns {"answer": "...", "mode": "..."}.

## Hosting

Render free web service: start command `python3 server.py`, health check path `/health`.
The free service sleeps when idle, so the first answer after a pause is slow.
