FROM python:3.12-slim
WORKDIR /app
# ffprobe: reads length, date and device from raw recordings (recordings.py scan)
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir fastapi==0.115.* "uvicorn[standard]==0.32.*" jinja2==3.1.* "psycopg[binary]==3.2.*"
COPY . .
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
