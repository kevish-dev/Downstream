# Downstream

Downstream is a local YouTube downloader. It saves verified full videos and clips directly to `~/Downloads`. It runs on your Mac and needs internet access to fetch videos from YouTube.

## Start on this Mac

1. Open the `downstream` project folder in `Downloads/VS_Stuff`.
2. Double-click **Start Downstream.command**. The first launch creates a project-local Python environment and installs the dependencies, requiring internet access.
3. Your browser opens **http://127.0.0.1:8765**. Keep the terminal window running while downloads prepare. Press Control-C in it to stop the server.

Prerequisites: **Python 3.11+, FFmpeg/ffprobe, and Node.js 22+ or Deno**. On a Mac with Homebrew, missing native tools can be installed with `brew install ffmpeg node python`. The launcher does not install or alter global system tools.

If macOS prevents opening the command file, open a terminal in the project folder and run:

```sh
python3 launch.py
```

## Download a video

1. Paste a public or unlisted video link and click **Inspect link**. Watch links, short links, Shorts and YouTube Studio video links work for videos that play while signed out. Studio links open the corresponding watch page without accessing your account.
2. For a clip, drag the handles or type start and end times in seconds, mm:ss or hh:mm:ss. You can include milliseconds. Click **Preview** to play the selection. **Reset** selects the full video.
3. Leave **Download quality** on **Original** or pick an available resolution and frame rate. Full videos and clips use the best available audio. The preview uses a lightweight track independently of this choice.
4. Choose a **File format**. MP4 is the default for both full videos and clips. Choose MKV to keep the source streams on full downloads.
5. Confirm you have permission and click **Download**. Leave the local process running until history shows the saved filename.

**Original** selects the best video and audio streams that YouTube makes available to the extractor. YouTube does not provide the creator’s upload master. The file format is independent of your selected resolution and frame rate.

**MP4** uses H.264 for standard video, 10-bit HEVC for HDR, and AAC for audio. Full downloads copy compatible tracks and convert the others locally. Conversion can affect quality and take extra time, especially for 4K video.

**MKV** keeps both streams unchanged on full downloads. For accurate cuts, FFmpeg re-encodes video for both formats. MP4 clips also encode audio to AAC, while MKV clips copy the original audio. Network buffers and keyframe seeks can fetch extra data. Retrying a job keeps its original file format.

The local preview streams a lightweight track from the current inspection through FFmpeg. If a compatible track is unavailable, Downstream tries the YouTube player. Some videos restrict preview or downloading.

Downloads reuse inspected stream details. Eligible HTTP downloads use adaptive aria2 transfers when installed (`brew install aria2`). Fragment downloads can use eight concurrent requests. The displayed Mbps is measured transfer throughput. Source limits, connection conditions, disk speed and encoding time affect completion.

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

## Limits and file lifecycle

- Two active jobs, up to 20 queued/active jobs, and two simultaneous inspections.
- 8 GiB maximum per downloaded stream, approximately 16 GiB of intermediate downloads per job. Final conversion may temporarily need additional disk space. These limits are guardrails, not a filesystem quota.
- Inspection expires after 15 minutes. Inspect the URL again if it expires before queueing.
- Network retries are bounded; each native download/conversion process has a two-hour deadline.
- Stream progress represents the **current stream**, not overall job completion. Processing and verification have separate states.
- History persists across restarts. Active jobs become interrupted and require an explicit retry; available partial transfers can resume.
- Completed local files stay in Downloads. Repeated filenames get a numbered suffix. Removing history does not delete those files. Unfinished temporary files expire after 24 hours.
- Closing the browser does not stop a download while the server stays running. Closing the server stops active workers. A new random local session is issued on restart.

## Troubleshooting

**HTTP 403 while trimming.** Downstream retries once with fresh media links. If the clip still fails, open **Download history** and choose **Trim locally** on the failed clip. This downloads the full selected tracks temporarily and uses FFmpeg to cut the original interval on your Mac. Only the verified clip is saved in Downloads. This uses more bandwidth and disk space and still requires YouTube to serve the full tracks. **Retry** keeps the usual partial download method.

**Setup needed:** Check your installation of yt-dlp, FFmpeg, ffprobe, and the JavaScript runtime.

**YouTube rejected the request / bot check:** Update yt-dlp and retry after waiting. Some videos or network environments will remain inaccessible. This app does not bypass authentication, geographic restrictions, subscriptions, DRM, or platform bot checks.

**Format unavailable:** Inspect the video again. Exact stream IDs can change. No lower quality is silently substituted.

**No 4K:** The original video may lack that playback version, high-resolution processing may still be running, or the engine may not currently receive it. The page shows the selected resolution.

**Cannot save:** Check that your Mac allows the launcher to write to Downloads and that you have enough disk space.

## Development and checks

```sh
.venv/bin/python -m pip install -e '.[test]'
.venv/bin/python -m pytest -q
node --test tests/trim.test.mjs
node --check downstream/static/app.js
```

For a live test on a video you can download, run `.venv/bin/python -m downstream.check_video 'YOUTUBE_LINK'`. It verifies a short local preview and downloads up to three seconds at Original and one lower resolution when available. It decodes both audio and video and deletes its temporary media and test history on exit.

Offline tests use deterministic synthetic video and audio fixtures, real FFmpeg verification, and mocked extraction where appropriate. They do not require YouTube network access. See `docs/VERIFICATION.md` for the checks actually completed in this session and any live-network limitation.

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

