FROM python:3.11-slim@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/home/deepsafety
WORKDIR /app

COPY requirements.lock /app/
RUN python -m pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements.lock
COPY pyproject.toml README.md LICENSE MANIFEST.in /app/
COPY deepsafety /app/deepsafety

RUN python -m pip install --no-cache-dir --no-build-isolation --no-deps . && \
    python -m pip check && \
    install -d -o 10001 -g 10001 -m 0700 /home/deepsafety

USER 10001:10001
EXPOSE 8000

CMD ["python", "-m", "uvicorn", "deepsafety.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers"]
