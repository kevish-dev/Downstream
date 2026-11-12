# Deployment

## What is ready

The repository contains a Docker backend and a static frontend export configured for Vercel. You can also run the whole website on one Docker host. A public, multi-user service remains outside this personal-workspace release: everyone using the shared access key can see and manage the same jobs.

## Can the whole app run on Vercel?

Do not deploy this backend as an ordinary Vercel Function. It relies on one persistent Python process, local SQLite/history, long-lived workers, FFmpeg, aria2, and potentially multi-gigabyte files. Standard Function execution, storage, and payload constraints do not match this architecture. See [Vercel Functions limits](https://vercel.com/docs/functions/limitations).

Use **Vercel for the frontend and a persistent Docker server for the backend**. API calls and file saves go directly from the browser to the backend; files do not pass through a Vercel proxy. On this setup the backend's network connection determines YouTube transfer speed. The user's connection determines the final backend-to-browser save speed.

## 1. Deploy the backend

Use a host that can run the supplied Dockerfile continuously with a persistent writable disk. Examples of compatible infrastructure include a Linux VPS or a persistent container service. Supply:

- `DOWNSTREAM_HOST=0.0.0.0`
- `PORT=8765` (or the port supplied by your host)
- `DOWNSTREAM_DATA_DIR=/data`
- `DOWNSTREAM_API_KEY`: a long random secret; generate it locally with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`
- `DOWNSTREAM_ALLOWED_HOSTS=api.your-domain.com` (your actual backend hostname, no scheme)
- `DOWNSTREAM_ALLOWED_ORIGINS=https://your-frontend.vercel.app` (exact frontend origin, no wildcard; multiple origins can be comma-separated)

Mount persistent storage at `/data`, owned/writable by the image's `appuser`. Give it enough space for simultaneous source, merged, converted, and temporary files. The default guard allows 8 GiB per stream, so a small disk cannot support the largest downloads. One Uvicorn process only; do not horizontally scale independent copies sharing one SQLite workspace. Configure an HTTPS reverse proxy with long download timeouts and streaming/range responses. Do not put an access key in a repository, URL, or Vercel public environment variable.

The Docker image installs FFmpeg, aria2, Node.js 22, and the Python requirements. No paid download API or YouTube API key is needed. Verify your host's acceptable-use policies and upstream access for your authorized use.

## 2. Deploy the frontend on Vercel

1. Import `kevish-dev/Downstream` from GitHub.
2. Keep repository root as Root Directory. Framework preset: **Other**.
3. Build command: `node scripts/build-frontend.mjs`.
4. Output directory: `dist`.
5. Add environment variable `DOWNSTREAM_BACKEND_URL=https://api.your-domain.com`.
6. Deploy. Set the exact deployed frontend origin in the backend's `DOWNSTREAM_ALLOWED_ORIGINS` and restart the backend.

`vercel.json` already sets the build and output configuration. The backend URL must be an HTTPS origin without a path, query, credentials, or secret. Preview deployments need their own explicitly allowed origin; production authorization is not automatically granted to all `*.vercel.app` deployments. A frontend deployment without its backend is only an interface, not a functional downloader.

## 3. Connect and download

Open the frontend. Enter the backend's shared access key when prompted. The frontend retains it only in page memory and sends it as a Bearer header to the HTTPS backend. Reloading requires entering it again. It is never embedded in the static build or stored in localStorage.

Save file requests obtain a signed link that expires after two minutes. The actual file is then downloaded directly from the backend. A leaked link grants temporary access to that one file; avoid sharing it. Already-open streams may finish after link expiry, but restarting a range request after expiry may require choosing Save file again.

## Local mode

No deployment settings are required locally. Run `python3 launch.py` and use the website. On macOS install aria2 with `brew install aria2` to enable parallel HTTP downloads. If missing, Auto falls back to Standard. FFmpeg and a supported Node/Deno runtime are still needed.

## Auto transfer mode

- Auto applies aria2 to known-size HTTP streams of at least 4 MiB; smaller/unknown-size streams use native downloading. Fragmented protocols continue using yt-dlp's four-fragment mode.
- Begin with up to four connections per stream.
- After a ten-second observation window, try up to eight connections only if more than 16 MiB remains.
- After a further ten seconds, retain eight only if measured throughput improved at least 15%; otherwise revert to four. aria2 may reconnect when applying changes, retaining its piece map. This is a bounded heuristic, not a causal bandwidth benchmark.
- Errors or a sustained stall fall back to the native downloader. Sparse parallel partials are discarded before native fallback, so missing byte ranges cannot be mistaken for a complete contiguous prefix. Auto retries can resume valid aria2 partials when the source supports them.
- Standard explicitly uses the native downloader. It also discards any incompatible parallel partial before retrying.
- No artificial speed limit or claim to saturate your ISP connection. Measured speed is received bytes over a rolling window; MB/s and Mbps are both shown. Processing remains a separate stage.

## Inputs still needed to deploy

A backend hosting account with persistent disk, the backend HTTPS hostname, your Vercel project/domain, and your chosen shared access key. No accounts have been created or hosting charges incurred by this change. This is deployment-ready source, not a claim that public infrastructure has already been provisioned.
