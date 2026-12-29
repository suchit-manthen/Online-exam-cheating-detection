FROM python:3.12-slim

ARG REQUIREMENTS_FILE=requirements.txt

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TF_ENABLE_ONEDNN_OPTS=0 \
    HOME=/home/appuser \
    DEEPFACE_HOME=/tmp/deepface \
    KERAS_HOME=/tmp/keras \
    TORCH_HOME=/tmp/torch \
    XDG_CACHE_HOME=/tmp/.cache \
    YOLO_CONFIG_DIR=/tmp/Ultralytics \
    MPLCONFIGDIR=/tmp/matplotlib \
    PORT=5000 \
    GUNICORN_THREADS=4 \
    GUNICORN_TIMEOUT=180

# Minimal headless runtime shared libraries for OpenCV-headless, MediaPipe, Node.js JS coding runner, and healthcheck
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    libgomp1 \
    libgl1 \
    libegl1 \
    nodejs \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid 10001 appuser && \
    useradd --uid 10001 --gid appuser --create-home --shell /bin/bash appuser

WORKDIR /app

COPY requirements*.txt ./
RUN pip install --upgrade pip && \
    if [ "${REQUIREMENTS_FILE}" = "requirements.txt" ]; then \
        pip install --index-url https://download.pytorch.org/whl/cpu torch torchvision; \
    fi && \
    pip install -r "${REQUIREMENTS_FILE}" && \
    if [ "${REQUIREMENTS_FILE}" = "requirements.txt" ]; then \
        pip uninstall -y opencv-python opencv-contrib-python || true; \
        pip install --no-deps --force-reinstall "opencv-contrib-python-headless>=4.10,<4.12"; \
    fi

COPY --chown=appuser:appuser . .
# Keep ML cache directories writable across both UID 10001 (Docker/Render) and UID 1000 (Hugging Face Spaces)
RUN mkdir -p /tmp/Ultralytics /tmp/matplotlib /tmp/keras /tmp/torch /tmp/.cache /tmp/deepface /home/appuser/.deepface && \
    chown -R appuser:appuser /app /home/appuser /tmp/Ultralytics /tmp/matplotlib /tmp/keras /tmp/torch /tmp/.cache /tmp/deepface && \
    chmod -R a+rX /app && \
    chmod -R 1777 /tmp/Ultralytics /tmp/matplotlib /tmp/keras /tmp/torch /tmp/.cache /tmp/deepface /home/appuser/.deepface

USER appuser

EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://localhost:${PORT:-5000}/health" || exit 1

# Default to GUNICORN_WORKERS=2 when REDIS_URL is configured (or 1 for single-process InMemory fallback),
# while honoring explicit GUNICORN_WORKERS and GUNICORN_THREADS overrides.
CMD ["sh", "-c", "WORKERS=\"${GUNICORN_WORKERS:-}\"; if [ -z \"$WORKERS\" ]; then if [ -n \"${REDIS_URL:-}\" ]; then WORKERS=2; else WORKERS=1; fi; fi; exec gunicorn app:app --bind \"0.0.0.0:${PORT:-5000}\" --workers \"$WORKERS\" --threads \"${GUNICORN_THREADS:-4}\" --timeout \"${GUNICORN_TIMEOUT:-180}\""]
