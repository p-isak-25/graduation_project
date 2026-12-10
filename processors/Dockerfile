# syntax=docker/dockerfile:1
FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Pin versions to match the current Windows `python_env` as closely as possible.
# For smaller image size, install CPU-only torch.
RUN pip install --no-cache-dir --upgrade pip \
  && pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.10.0 \
  && pip install --no-cache-dir \
    accelerate==1.13.0 \
    transformers==5.3.0 \
    sentencepiece==0.2.1 \
    safetensors==0.7.0 \
    confluent-kafka==2.13.2

# Copy only what we need for runtime (avoid copying Windows `python_env`).
COPY absa-processor.py /app/absa-processor.py
COPY nli-processor.py /app/nli-processor.py

COPY fine-tuned_model_weights/absa_model_weights /app/absa_model_weights
COPY base_model_weights/nli_model_weights /app/nli_model_weights

# Default command is overridden by docker-compose.
CMD ["python", "/app/absa-processor.py"]

