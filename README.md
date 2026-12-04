# GINI — Local-First AI Assistant

Zero-cloud-API, local-first AI assistant with a clean, minimal web interface, persistent per-user SQLite memory, offline document search, exact arithmetic, and local Ollama inference (`gini-1.5b` / `qwen2.5:1.5b`).

## Directory Structure

```text
gini/
├── frontend/                  # Minimal, clean web UI (zero-build HTML/CSS/JS + Python proxy)
│   ├── index.html             # Chat workspace, collapsible sidebar, memory & settings modals
│   ├── styles.css             # Warm light/dark themes & responsive layout
│   ├── app.js                 # SSE streaming, Stop cancel, Markdown renderer, per-browser memory ID
│   ├── serve.py               # Zero-dependency HTTP static server + /api proxy
│   └── run.bat
├── server/                    # Zero-dependency Python stdlib AI server (:8000)
│   ├── app.py                 # /health, /chat, /chat/stream, /chat/cancel, /memory/{user_id}, /docs/local
│   ├── memory_store.py        # Thread-safe SQLite session & fact persistence
│   ├── local_docs.py          # Offline keyword RAG over server/data/documents/*.md|*.txt
│   ├── fast_tools.py          # Instant offline fast-path & strict RPN arithmetic evaluator
│   ├── data/documents/        # Drop your .md or .txt notes here
│   ├── .env.example
│   └── run.bat
├── llm/                       # Model customization & fine-tuning kit
│   ├── Modelfile.instant      # Path A: Instant customization on top of qwen2.5:1.5b (no GPU needed)
│   ├── Modelfile              # Path B: Load fine-tuned GGUF weights into Ollama
│   ├── prepare_dataset.py     # JSONL dataset validator & train/val splitter
│   ├── finetune_qwen_qlora.py # Free T4 GPU QLoRA script
│   ├── GINI_Colab_QLoRA.ipynb # 1-click Google Colab training notebook
│   └── dataset/gini_seed.jsonl
├── deploy/
│   └── FREE_HOSTING.md        # Free Hugging Face Spaces Docker deployment guide
├── docs/
│   └── HARDWARE.md            # Measured laptop hardware profile & CPU-only inference defaults
├── Dockerfile                 # Container for free Hugging Face Spaces hosting (port 7860)
├── launcher.py                # Unified launcher (Ollama + server + frontend)
└── start_gini.bat             # Windows 1-click launcher
```

---

## Quick Start (Local, Zero Cost)

1. **Install [Ollama](https://ollama.com/)** and pull the base model:
   ```powershell
   ollama pull qwen2.5:1.5b
   ollama create gini-1.5b -f llm/Modelfile.instant
   ```
2. **Launch GINI** (zero `pip` or `npm` dependencies needed):
   ```powershell
   python launcher.py
   ```
   Or double-click `start_gini.bat`, then open `http://127.0.0.1:3000`.

---

## Capabilities

- **Streaming chat & stop control:** Live SSE responses via Ollama (`gini-1.5b` / `qwen2.5:1.5b`) or `llama.cpp`.
- **Persistent memory:** Say `remember my favorite editor is Neovim` or `what is my favorite editor` — stored per user in SQLite and injected into context automatically.
- **Local document RAG:** Place `.md` or `.txt` files in `server/data/documents/` and ask questions about your notes.
- **Instant offline fast-path & math:** Deterministic shunting-yard arithmetic (`Calculate (128 * 45) / 12 + 37`) without `eval()`.

---

## Free Cloud Hosting & Fine-Tuning

- **Free server hosting:** See [deploy/FREE_HOSTING.md](deploy/FREE_HOSTING.md) to deploy the included [Dockerfile](Dockerfile) on **Hugging Face Spaces (Free CPU Basic · 16 GB RAM)**.
- **Optional QLoRA fine-tuning:** Open [llm/GINI_Colab_QLoRA.ipynb](llm/GINI_Colab_QLoRA.ipynb) on a free Google Colab T4 GPU to train custom weights and export `gini-1.5b-q4_k_m.gguf`.
