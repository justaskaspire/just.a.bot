# Build Python dependencies (including the tgcrypto C extension) separately.
FROM python:3.13-slim AS builder

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt


# Runtime image: no compiler or development toolchain.
FROM python:3.13-slim AS runtime

WORKDIR /app

# FFmpeg/FFprobe are required for video compression and splitting.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /install/ /usr/local/
COPY . .

CMD ["python", "-u", "main.py"]
