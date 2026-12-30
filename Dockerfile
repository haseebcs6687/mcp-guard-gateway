FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY mcp_guard mcp_guard
COPY demo_servers demo_servers

RUN useradd --system --uid 10001 guard && mkdir /data && chown guard /data
USER guard
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"]
CMD ["python", "-m", "mcp_guard", "serve", "--config", "/config/guard.yaml", "--host", "0.0.0.0"]
