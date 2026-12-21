FROM python:3.11-slim

RUN useradd --create-home --uid 1000 sandbox

WORKDIR /app

RUN pip install --no-cache-dir \
    pandas numpy python-dateutil dateparser rapidfuzz ftfy unidecode \
    regex openpyxl pyarrow

# Built-in operations are baked into the image so every curation step can run as a
# real Python script inside the sandbox (no host-side execution path).
# Build context is the repo root:  docker build -t curation-sandbox:latest -f sandbox/Dockerfile .
COPY sandbox/runner.py /app/runner.py
COPY backend/app/ops /app/app/ops
COPY sandbox/app_init.py /app/app/__init__.py

USER sandbox

ENTRYPOINT ["python", "/app/runner.py"]
