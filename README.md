# Downstream

A website that discovers available YouTube video and audio streams, prepares your chosen format, and lets your browser save the verified file to your computer.

**This release is website-only.** A Python command starts the local web server; there is no standalone download CLI. The app is intended for one person on their own computer. No YouTube API key, paid API, or account cookies are needed for supported public videos.

## Start on this Mac

1. Open the `downstream` project folder in `Downloads/VS stuff`.
2. Double-click **Start Downstream.command**. The first launch creates a project-local Python environment and installs the dependencies, requiring internet access.
3. Your browser opens **http://127.0.0.1:8765**. Keep the terminal window running while downloads prepare. Press Control-C in it to stop the server.

Prerequisites: **Python 3.11+, FFmpeg/ffprobe, and Node.js 22+ or Deno**. On a Mac with Homebrew, missing native tools can be installed with `brew install ffmpeg node python`. The launcher does not install or alter global system tools.

If macOS prevents opening the command file, open a terminal in the project folder and run:

```sh
python3 launch.py
```

The website includes a visible **How to use** section. See `docs/YOUR-INPUTS.md` for the inputs you need; nothing else is required to finish this local release.

## Transfer speed and hosted deployment

**Auto** now uses aria2 for eligible HTTP streams, starts with four connections, and trials eight on longer transfers. It retains eight only when measured throughput improves. Standard mode and safe native fallback are available. On macOS: `brew install aria2`. The Docker image includes it. The interface shows MB/s, Mbps, received bytes, and connection count. Source quality remains the default; no bandwidth guarantee is implied.

**Vercel:** the frontend can deploy there using the included `vercel.json`. The persistent download backend must run on a Docker-capable host. See [Deployment guide](docs/DEPLOYMENT.md) for exact environment variables, authentication, persistent storage, and frontend setup.

## Use the website

1. Paste a YouTube watch URL, short link, Shorts URL, or finished livestream URL.
2. Click **Inspect link**. Only qualities actually returned for that video appear.
3. Choose **Video + audio** or **Audio only**, then select a stream. **Best available** uses the engine's quality ordering. Resolution alone is not a complete quality ranking.
4. For video-only streams, select an audio track. Change the output format if needed.
5. Optionally request metadata, a separate thumbnail, or one subtitle track. Creator captions and automatically generated captions are identified separately.
6. Confirm that you have permission to download the content, then click **Prepare download**.
7. When verification finishes, click **Save file**. Captions and thumbnails, if requested, have their own save links.

The server cannot silently write to an arbitrary browser folder. Your browser controls where the final file is saved. To choose each location, enable its “Ask where to save each file” setting. The project folder and browser download folder are separate settings.

## Supported exports

| Export | Behavior |
| --- | --- |
| MKV | Default video output. Merges/remuxes source streams without re-encoding. |
| MP4, source codecs | Preserves the selected codecs if the container supports them. Playback compatibility varies by device. |
| WebM | Requires VP8/VP9/AV1 and Opus/Vorbis. Incompatible selections are rejected. |
| MP4, H.264 + AAC | Explicit SDR compatibility conversion. Slower and potentially lossy; resolution and frame rate are verified. HDR conversion is rejected because this release has no tone mapping. |
| Original audio | Saves the chosen available audio stream without re-encoding. |
| MP3, M4A, Opus | Audio exports; incompatible source codecs require lossy conversion. |
| FLAC, WAV | Supported exports, but do not restore quality missing from a lossy source. Files can be much larger. |

4K, 60 fps, HDR, lower resolutions, and different languages appear only when available to the engine. Downloaded playback streams are not the creator's original uploaded master. There is no silent fallback to another stream when an exact selection fails.

## Manual setup

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m downstream
```

On Windows, use `.venv\Scripts\python.exe` for the Python commands. The double-click launcher is for macOS. A system FFmpeg and supported JavaScript runtime must be on `PATH`.

To update the extractor after a YouTube change:

```sh
.venv/bin/python -m pip install --upgrade 'yt-dlp[default]'
```

Stop and restart the server after upgrading. `requirements-lock.txt` records the exact Python dependencies used for the delivered version. Use `python -m pip install -r requirements-lock.txt` before installing this package with `--no-deps` if reproducing that environment. Keep the extractor updateable instead of assuming a frozen version will work indefinitely.

## Deployment and configuration

Run **one server process**. The service uses a SQLite job history and two managed download threads, each starting an isolated native download process. This is suitable for a personal website and small local workloads, not a public multi-user SaaS.

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `PORT` | `8765` | Website port. |
| `DOWNSTREAM_HOST` | `127.0.0.1` | Bind address. Non-loopback binding requires an access key. |
| `DOWNSTREAM_DATA_DIR` | `.downstream` | SQLite history and temporary media, relative to the launch directory. |
| `DOWNSTREAM_API_KEY` | Random local session | Explicit access key for remote access; enter it in the browser connection dialog. |
| `DOWNSTREAM_ALLOWED_HOSTS` | Localhost hosts only | Comma-separated additional hostnames if serving behind your own HTTPS proxy. |

For your own remote server, use a real HTTPS reverse proxy, a long random access key, and one process. All users of a shared key share the same jobs and files. There is no user isolation. The application denies cross-origin requests; serve the frontend and API from the same origin. Do not expose the unauthenticated local mode through a tunnel or reverse proxy. **Per-user accounts, quotas, distributed queues, and public hosting hardening are roadmap items.**

Static hosting and Cloudflare Workers alone cannot execute the native FFmpeg/yt-dlp worker required by this implementation. The complete functional website runs locally or on a conventional Python host/container. No incomplete static-only copy has been published.

### Docker

```sh
export DOWNSTREAM_API_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
echo "$DOWNSTREAM_API_KEY"
docker compose up --build
```

Open the same local URL and enter the generated key in the connection dialog. The Docker image includes FFmpeg and Node.js 22. Its named volume stores temporary downloads and history. The compose file deliberately publishes only on loopback; the container still requires an explicit key because its process binds to all container interfaces.

## Limits and file lifecycle

- Two active jobs, up to 20 queued/active jobs, and two simultaneous inspections.
- 8 GiB maximum per downloaded stream, approximately 16 GiB of intermediate downloads per job. Final conversion may temporarily need additional disk space. These limits are guardrails, not a filesystem quota.
- Inspection expires after 15 minutes. Inspect the URL again if it expires before queueing.
- Network retries are bounded; each native download/conversion process has a two-hour deadline.
- Stream progress represents the **current stream**, not overall job completion. Processing and verification have separate states.
- History persists across restarts. Active jobs become interrupted and require an explicit retry; available partial transfers can resume.
- Temporary files expire 24 hours after job creation, checked at startup and every five minutes. History remains with an Expired status until removed. Remove deletes local temporary media and the history record, not browser-saved copies.
- Closing the browser does not stop a download while the server stays running. Closing the server stops active workers. A new random local session is issued on restart.

## Troubleshooting

**Setup needed:** Open Settings to check yt-dlp, FFmpeg, ffprobe, and the JavaScript runtime.

**YouTube rejected the request / bot check:** Update yt-dlp and retry after waiting. Some videos or network environments will remain inaccessible. This app does not bypass authentication, geographic restrictions, subscriptions, DRM, or platform bot checks.

**Format unavailable:** Inspect the video again. Exact stream IDs can change. No lower quality is silently substituted.

**No 4K:** The original video may lack that playback version, high-resolution processing may still be running, or the engine may not currently receive it. The UI lists available streams rather than inventing missing options.

**Captions unavailable:** Select a caption track shown in the inspection. Some caption downloads are separately rate-limited by YouTube and can fail a job. Retry without captions if necessary.

**File expired:** Prepare it again. Already saved browser downloads are unaffected.

## Development and checks

```sh
.venv/bin/python -m pip install -e '.[test]'
.venv/bin/python -m pytest -q
node --check downstream/static/app.js
```

Tests use deterministic synthetic video and audio fixtures, real FFmpeg verification, and mocked extraction where appropriate. They do not require YouTube network access. See `docs/VERIFICATION.md` for the checks actually completed in this session and any live-network limitation.

## Documents

- `docs/PRD.md`: product requirements, feature matrix, acceptance criteria, architecture, rollout, and roadmap.
- `docs/VERIFICATION.md`: validation results and remaining limitations.
- `docs/API.md`: request/response and job-state contract.

## Source references

- [yt-dlp documentation](https://github.com/yt-dlp/yt-dlp)
- [Current JavaScript runtime setup](https://github.com/yt-dlp/yt-dlp/wiki/EJS)
- [FFmpeg stream copying](https://ffmpeg.org/ffmpeg.html#Streamcopy)
- [YouTube terms](https://www.youtube.com/t/terms)

Use this tool only where you have the necessary rights and authorization. A creator's copyright permission and YouTube's platform permissions are separate considerations.

