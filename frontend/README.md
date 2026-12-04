# GINI Frontend

Minimal, local-first web chat UI/UX for GINI. Zero Node/build dependencies — runs directly with Python's standard library.

## Features

- **Minimal dual-theme UI** — warm parchment light mode and deep charcoal dark mode (`localStorage` persisted).
- **Real-time SSE streaming** — connects to `/api/chat/stream` with live token rendering and **Stop** cancellation (`/api/chat/cancel`).
- **Offline Markdown renderer** — fenced code blocks with language labels & one-click copy, inline code, lists, headings, and blockquotes.
- **Local conversation sidebar** — create, switch, and delete chat threads saved in `localStorage`.
- **Voice input & read-aloud** — browser `SpeechRecognition` and `speechSynthesis`.
- **Memory & Notes modal** — inspect or clear per-browser saved memories and view indexed local documents.

## Run

1. Start the local GINI LLM server (`server/run.bat` or `python server/app.py` on `http://127.0.0.1:8000`).
2. Start the frontend:
   ```bat
   cd frontend
   run.bat
   ```
   Or directly with Python:
   ```powershell
   python serve.py
   ```
3. Open `http://127.0.0.1:3000`.
