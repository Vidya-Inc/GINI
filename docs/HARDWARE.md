# Hardware Profile — measured, not assumed

Profiled on 2026-09-26 (master-prompt rule 1). This profile drives every
default: model choice, quantization, context length, CPU-only inference.

| Item | Value |
|---|---|
| OS | Windows 10 Pro, 64-bit |
| CPU | Intel Core i5-7200U @ 2.5 GHz (2 cores / 4 threads) |
| GPU | AMD Radeon R5 M430 (2 GB DDR3) + Intel HD 620 — **unusable for LLM inference** (no CUDA/ROCm; Ollama offload corrupts output) |
| RAM | 3.9 GB total (≈1.6-2.5 GB realistically available) |
| Storage | ~975 GB free across C:/D:/E: |
| Ollama | 0.34.4 |
| Installed model | `qwen2.5:1.5b` (Q4_K_M, 986 MB) |

## Decisions derived from this profile

- **Model:** `qwen2.5:1.5b` Q4_K_M — the largest model this RAM supports
  comfortably at usable speed. Bigger models swap and freeze the machine.
- **Inference device:** `OLLAMA_NUM_GPU=0` (CPU-only, forced). The R5 M430
  corrupts generation when Ollama offloads to it.
- **Context:** `OLLAMA_CTX=2048` — keeps the KV-cache small on 3.9 GB.
- **Threads:** `OLLAMA_NUM_THREAD` unset → Ollama uses physical cores.
- **Unload:** `POST /models/unload` frees ~1 GB RAM when the model isn't needed.
- **Known speed:** ~0.5 s fast-path replies; 6-45 s per local-model answer
  depending on memory pressure. Close browsers while using the local model.
- **Fine-tuning:** NOT viable on this machine (no CUDA, 2 GB VRAM). The honest
  path is system prompts + memory + local-docs retrieval; LoRA only on rented
  GPUs later.

Re-run `setup.bat` (or `backend/scripts/setup_local.py`) after hardware changes.
