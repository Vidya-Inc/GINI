# Production container for GINI (e.g. Hugging Face Spaces CPU Basic 16 GB or VPS)
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates zstd \
    && rm -rf /var/lib/apt/lists/*

# Install Ollama inside container
RUN curl -fsSL https://ollama.com/install.sh | sh

WORKDIR /app
COPY server ./server
COPY frontend ./frontend
COPY llm ./llm

# Persistent/writable dirs for non-root container user (mount volume at /app/server/data for durability)
RUN mkdir -p /app/server/data/documents /app/server/data/users /tmp/ollama \
    && chmod -R 777 /app/server/data /tmp/ollama

ENV HOME=/tmp/ollama \
    OLLAMA_MODELS=/tmp/ollama/models \
    PYTHONUNBUFFERED=1 \
    GINI_HOST=127.0.0.1 \
    GINI_PORT=8000 \
    GINI_FRONTEND_HOST=0.0.0.0 \
    GINI_FRONTEND_PORT=7860 \
    GINI_REQUIRE_AUTH=true \
    GINI_COOKIE_SECURE=auto \
    GINI_CHAT_RATE_LIMIT_PER_MIN=30 \
    GINI_FRAME_OPTIONS="" \
    GINI_FRAME_ANCESTORS="'self' https://huggingface.co https://*.hf.space" \
    GINI_MODEL=gini-1.5b \
    GINI_NUM_GPU=0 \
    GINI_NUM_CTX=2048

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD curl -sf http://127.0.0.1:7860/api/health >/dev/null || exit 1

CMD ["/bin/sh", "-c", "set -e; ollama serve & (until curl -sf http://127.0.0.1:11434/api/tags >/dev/null; do sleep 1; done; if ! ollama list | grep -q 'gini-1.5b'; then ollama pull qwen2.5:1.5b && ollama create gini-1.5b -f /app/llm/Modelfile.instant; fi) & python3 /app/server/app.py & BACKEND_PID=$!; python3 /app/frontend/serve.py & FRONTEND_PID=$!; while kill -0 $BACKEND_PID 2>/dev/null && kill -0 $FRONTEND_PID 2>/dev/null; do sleep 2; done; exit 1"]
