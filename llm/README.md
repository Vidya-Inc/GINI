# GINI Model Customization Pipeline (100% Free)

## Path A — Instant Customization (No GPU Needed)

Customize GINI immediately on top of `qwen2.5:1.5b` using an Ollama `Modelfile` (baked-in persona, few-shot behavior, and CPU-safe settings) paired with SQLite Memory and Local Docs RAG in `server/`:

```powershell
ollama pull qwen2.5:1.5b
ollama create gini-1.5b -f llm/Modelfile.instant
```

---

## Path B — Full LoRA Fine-Tuning (Free Cloud GPU)

Train your own custom **`gini-1.5b`** model from **`Qwen/Qwen2.5-1.5B-Instruct`** (Apache-2.0) on a free Google Colab or Kaggle T4 GPU, quantize it to a `~1 GB` `Q4_K_M` GGUF file, and run it locally with zero external APIs.

## 1. Prepare Dataset (Local)

Edit or expand `llm/dataset/gini_seed.jsonl`, then validate and split it:

```powershell
python llm/prepare_dataset.py
```

When running in Colab/Kaggle, blend in general instruction samples so the model stays sharp across general coding & reasoning:

```bash
python llm/prepare_dataset.py --mix-hf yahma/alpaca-cleaned --mix-count 400
```

## 2. Fine-Tune on Free Colab / Kaggle GPU

In a free **T4 GPU** notebook:

```bash
pip install -q transformers datasets peft trl bitsandbytes accelerate
python llm/prepare_dataset.py --mix-hf yahma/alpaca-cleaned --mix-count 400
python llm/finetune_qwen_qlora.py --epochs 3
```

## 3. Convert to GGUF (`Q4_K_M`, ~1 GB)

```bash
git clone --depth 1 https://github.com/ggml-org/llama.cpp
cmake -B llama.cpp/build llama.cpp && cmake --build llama.cpp/build --target llama-quantize -j
python llama.cpp/convert_hf_to_gguf.py outputs/gini-1.5b-merged --outfile gini-1.5b-f16.gguf --outtype f16
./llama.cpp/build/bin/llama-quantize gini-1.5b-f16.gguf gini-1.5b-q4_k_m.gguf Q4_K_M
```

(Optional) Host `gini-1.5b-q4_k_m.gguf` for free on **Hugging Face Hub** so you can download it anywhere.

## 4. Run Locally Behind GINI UI/UX

- **With Ollama:**
  ```powershell
  ollama create gini-1.5b -f llm/Modelfile
  ```
- **Or directly with `llama.cpp` (`llama-server`):**
  ```powershell
  llama-server -m gini-1.5b-q4_k_m.gguf --port 8080 -c 2048
  ```
  Then set `GINI_RUNTIME=llamacpp` when launching `server/app.py`.
