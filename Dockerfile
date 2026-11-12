FROM node:22-bookworm-slim AS runtime
FROM python:3.12-slim-bookworm
COPY --from=runtime /usr/local/bin/node /usr/local/bin/node
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg aria2 ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md ./
COPY downstream ./downstream
RUN pip install --no-cache-dir . && useradd --create-home appuser && mkdir /data && chown appuser:appuser /data
USER appuser
ENV DOWNSTREAM_HOST=0.0.0.0 DOWNSTREAM_DATA_DIR=/data PORT=8765
EXPOSE 8765
CMD ["python", "-m", "downstream"]

