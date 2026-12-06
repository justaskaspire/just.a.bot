FROM python:3.13-slim

WORKDIR /app

# deps del sistema para tgcrypto (opcional pero recomendado)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libssl-dev \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .


CMD ["python", "-u", "main.py"]