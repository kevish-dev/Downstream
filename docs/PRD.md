# Downstream — Product requirements document

**Release:** 0.1, personal website  
**Date:** 12 November 2026  
**Product owner:** User  
**Delivery:** Source project in `~/Downloads/VS stuff/downstream`  
**Scope decision:** Website only. Standalone CLI and desktop application are deferred.

## 1. Problem and outcome

A user has a YouTube video link and wants a file on their computer. Existing download interfaces often hide real quality choices, cap resolution, confuse container format with codec, or claim that converting lossy audio makes it lossless.

Downstream provides a browser workspace that discovers the available streams, lets the user choose a specific video/audio combination, prepares a file, verifies the requested resolution/frame rate and presence of audio, and offers a browser download.

**Primary success condition:** Given an accessible video with a 2160p60 stream, selecting that stream and a valid audio track produces a verified 2160p file at approximately the selected frame rate, with audio, without unrequested re-encoding or silent quality fallback.

The product downloads available playback representations. It does not promise the creator's uploaded master, unavailable formats, unprocessed higher qualities, universal video access, or indefinite reliability against an external service.

## 2. Audience and initial deployment

The first release serves one person using a local website on their own computer. Users interact through a browser; native processing runs behind the website. Keeping the server running allows jobs to continue after the tab closes.

The local bind address is loopback. The project is self-hostable on a conventional Python server; static-only hosting cannot run the native media worker. Remote access is an advanced option with an explicit shared access key and HTTPS reverse proxy. A shared key exposes one common workspace, not isolated user accounts.

### Goals

- Make every available video/audio stream selectable, including lower qualities, high frame rates, HDR, and language variants when returned by the extractor.
- Preserve the selected stream quality by default.
- Offer audio-only downloads and explicitly labeled conversions.
- Give honest job progress, actionable failure states, and verified completion.
- Save completed files to the user's computer using the browser download mechanism.
- Keep the website easy to launch, maintain, and inspect.

### Out of scope for this release

Standalone download CLI; native desktop wrapper; private/account-bound/members-only content; authentication-cookie import; DRM or access-control bypass; live recording; playlists/channel batches; paid subscriptions; multi-user accounts; arbitrary website extraction; automatic server-side export into the browser user's filesystem; guaranteed network speed; and public production SaaS deployment.

## 3. User stories and flows

| Story | Required outcome |
| --- | --- |
| Save maximum available video quality | Best available selects the extractor's preferred video; user can inspect actual resolution, frame rate, codec, and audio combination before queueing. |
| Save a smaller version | User selects an actual lower-resolution stream; no synthetic quality levels are invented. |
| Keep only audio | User sees audio-only streams and chooses original audio or a named export. |
| Keep a particular language | Available language metadata is displayed for audio tracks and captions. Missing language metadata is not fabricated. |
| Choose widely playable output | User explicitly requests H.264/AAC conversion and sees a warning about time and quality. HDR is rejected until tone mapping exists. |
| Keep working while a file prepares | A persistent server queue updates in the browser and survives tab refresh. |
| Recover from failure | User sees a useful error and can retry cancelled/failed/interrupted jobs. Exact-stream failure never silently chooses another quality. |
| Manage local storage | User can remove history and temporary files. Saved browser copies remain unaffected. |

### Main flow

Paste URL → inspect → review title/channel/duration → select video or audio → choose exact format → choose audio if needed → choose container/export → optional captions/thumbnail/metadata → confirm authorization → queue → download streams → merge/convert → verify → ready → Save file.

The browser owns the final save location. Its default download folder or “Ask where to save” setting determines the location. A successful preparation is distinct from successfully saving the file through the browser.

### Failure/recovery flow

Invalid URL → reject before extraction. Inspection expiration → request a new inspection. Stream inaccessible → fail with refresh guidance. Rate limit → advise waiting. Network disruption → bounded automatic retries, then actionable failure. User cancellation → stop the native process group, retain partial files for possible retry. Server restart → active states become Interrupted; user retries explicitly. Expiration → discard temporary files, retain an Expired history entry.

## 4. Feature requirements and status

“Implemented” means a source implementation is included. It is not a claim that every video or export was live-tested; completed validation is recorded separately in `VERIFICATION.md`.

| ID | Feature | Priority | Release status | Acceptance criterion |
| --- | --- | --- | --- | --- |
| F01 | YouTube watch, youtu.be, Shorts, and live-video URL parsing | P0 | Implemented | URLs canonicalize to one video ID; channels, playlists-only URLs, credentials, ports, and foreign hosts are rejected. |
| F02 | On-demand metadata inspection | P0 | Implemented | Return title, channel, duration, safe thumbnail, formats, captions, and inspection expiration. |
| F03 | Dynamic format discovery | P0 | Implemented | Display each valid, non-DRM video/audio stream; no hardcoded resolution ceiling. |
| F04 | Maximum available selection | P0 | Implemented | Use yt-dlp's format ordering and recommended IDs, rather than comparing bitrate across codecs. |
| F05 | Exact quality choice | P0 | Implemented | Display resolution, FPS, codec, container, and estimated/known size. Selected ID is validated against the inspection. |
| F06 | Source video with selected audio | P0 | Implemented | Video-only stream requires a returned audio track; muxed stream does not add duplicate audio. |
| F07 | Source-quality MKV/MP4/WebM | P0 | Implemented | Default to stream copying/remuxing. Reject incompatible WebM combinations. Container failure does not silently convert. |
| F08 | Audio-only source download | P0 | Implemented | Only the selected audio stream is downloaded; original format does not re-encode audio. |
| F09 | MP3, M4A, Opus, FLAC, WAV exports | P1 | Implemented | Named exports use FFmpeg through yt-dlp; UI describes loss/size implications accurately. |
| F10 | H.264/AAC MP4 conversion | P1 | Implemented for SDR | Explicit opt-in; preserves resolution/FPS where encoding succeeds; reject HDR instead of producing an unhandled color conversion. |
| F11 | Captions | P1 | Implemented | Select one returned manual or auto-caption language; offer converted SRT as a separate file. Caption failures are reported. |
| F12 | Thumbnail download | P1 | Implemented | Optional separate image artifact has its own download link. |
| F13 | File metadata | P1 | Implemented | Optional title/channel metadata through supported FFmpeg postprocessing. |
| F14 | Background queue | P0 | Implemented | Two workers; maximum 20 queued/active jobs; tab closure does not stop the server. |
| F15 | Progress and job stages | P0 | Implemented | Show current-stream percent, available transfer rate/ETA, and distinct processing/verification states. Never display a transfer as finished before verification. |
| F16 | Cancellation | P0 | Implemented | Cancel queued/active jobs; terminate the worker process group, including its FFmpeg child on macOS/Linux. |
| F17 | Retry and partial resume | P1 | Implemented | Explicit retry reuses the job directory so yt-dlp can resume compatible partials; do not guarantee resumption when upstream streams change. |
| F18 | Persistent history | P0 | Implemented | SQLite-backed history survives restart; active jobs become Interrupted. |
| F19 | Search/status filters | P1 | Implemented | Filter current history by title/channel and active/ready/attention states. |
| F20 | Verification | P0 | Implemented | ffprobe validates readable media, audio presence, and selected video height/frame rate before publishing the file link. |
| F21 | Browser file delivery | P0 | Implemented | Authenticated attachment response, correct filename, file-range support from Starlette; captions/images served separately. |
| F22 | Temporary cleanup | P0 | Implemented | Expire files after 24 hours from creation, checked at startup and every five minutes; user can remove completed/terminal records. |
| F23 | Dependency diagnostics | P1 | Implemented | Website reports yt-dlp version and availability of FFmpeg, ffprobe, and supported JS runtime. |
| F24 | Access and origin checks | P0 | Implemented | Local bootstrap session is HTTP-only/SameSite Strict; remote mode requires configured key; cross-origin mutations rejected. |
| F25 | Accessible responsive UI | P0 | Implemented | Keyboard focus, real form labels, status text, accessible radios, reduced-motion fallback, and small-screen layout. |
| F26 | Single-video authorization acknowledgement | P0 | Implemented | Job creation rejects requests without acknowledgement; no claim that acknowledgement itself grants platform permission. |
| F27 | Playlist and batch downloads | P2 | Deferred | Future bounded batch inspection, per-item status, aggregate storage budget. |
| F28 | Standalone CLI | P2 | Deferred by user | Future shared-engine interface with the same selection semantics. |
| F29 | Accounts and public hosting | P2 | Deferred | Per-user ownership, storage isolation, quotas, session lifecycle, abuse controls, and operational monitoring required. |
| F30 | Persistent external worker queue | P2 | Deferred | Redis/database-backed worker leases and resumable orchestration across multiple hosts. |
| F31 | Download sections, playlists, subtitle embedding, chapter splitting | P2 | Deferred | Each needs independent selection, output semantics, and acceptance testing. |

## 5. Quality and conversion rules

1. The highest resolution is not automatically the highest quality across all codecs, HDR variants, and frame rates. Use engine preference for the default, expose the attributes, and allow exact overrides.
2. Video format ID and optional audio format ID form the exact stream selection. Never hardcode YouTube itags.
3. Do not force H.264 for source-quality 4K. Prefer MKV when selected streams need flexible codec support.
4. Store the selection with the job. Re-resolve transient media locations inside the worker instead of sending signed media URLs to the browser.
5. “Original audio” means the selected available playback audio without re-encoding. “FLAC” does not imply lossless original recording quality.
6. Resolution verification compares the selected stream height exactly. Frame rate tolerance is 1.1 fps, permitting normal 59.94/60 and 29.97/30 differences. This is a structural check, not a perceptual quality guarantee.
7. Captions/thumbnail are separate artifacts. In this release, a failed optional postprocessor may fail the job; the user can inspect again and retry without that extra.

## 6. Architecture

```mermaid
flowchart LR
  B[Browser website] --> A[FastAPI service]
  A --> I[yt-dlp inspection subprocess]
  A --> D[(SQLite job history)]
  A --> Q[Bounded thread queue]
  Q --> Y[yt-dlp download subprocess]
  Y --> F[FFmpeg merge or conversion]
  F --> V[ffprobe verification]
  V --> T[Temporary job directory]
  T --> A
  A --> S[Authenticated browser file download]
```

The service runs as one Uvicorn process. Threads orchestrate external processes so native encoding does not run in the API event loop. SQLite writes are serialized. The same directory is reused on retry. A cancellation event coordinates process termination and prevents a cancelled job from becoming Completed.

### Dependencies

- Python 3.11+ and FastAPI/Uvicorn for the website and API.
- yt-dlp with its default extras, including current EJS support, for extraction/downloads.
- A supported JavaScript runtime; prefer installed Deno or Node. Keep versions compatible with the current extractor.
- FFmpeg for stream merging/conversion and ffprobe for verification.
- SQLite and local filesystem; no external database or paid API required.

### Data model

**Inspection:** random ID, canonical video URL, creation time, normalized metadata/format list/caption choices. Memory-only, 15-minute expiry, at most 100 records.

**Job:** random ID, creation/update timestamps, canonical URL, normalized inspection snapshot, exact request, selected format, status, transfer information, attempts, verification result, and artifact inventory. Stored in SQLite.

**Artifact:** job-relative filename, bytes, kind (`media`, `subtitle`, `thumbnail`). The server resolves only inventory entries; callers cannot supply arbitrary filesystem paths.

Signed stream URLs, raw account cookies, extractor credentials, and raw extractor logs are not persisted or returned by the application.

## 7. Nonfunctional requirements

| Area | Requirement / target |
| --- | --- |
| Interaction | Interface remains responsive during inspections/downloads; inspect button prevents duplicate concurrent submission from the same form. |
| Status freshness | Poll active jobs approximately every second in a visible tab; slow polling in inactive tabs. Network conditions can increase delay. |
| Inspection | Bound a single inspection to 70 seconds; return a clear timeout message. Upstream latency is not guaranteed. |
| Processing | Two-hour deadline per download or conversion subprocess; bounded network retries. |
| Storage | 8 GiB per downloaded stream, approximate 16 GiB download-directory guard, minimum 512 MB free at queue time. Encoding may require more; a true disk quota is deferred. |
| Queue | Two active workers, 20 queued/active jobs, two inspections. |
| Rate limiting | Ten inspections and twenty job submissions per minute per client; session attempts also limited. This is a personal-instance guard, not public anti-abuse infrastructure. |
| Privacy | No analytics/tracking. User can remove jobs and temporary media. History is local and shared within the instance. |
| Security | Canonicalized allowlisted input URLs; argument-array subprocesses; HTTP-only local sessions; strict origin checking; trusted hosts; no arbitrary file endpoint; CSP; no credentials in URLs. |
| Compatibility | Current Chrome/Edge/Safari/Firefox with HTML file downloads. macOS launcher plus manual Python setup and Docker configuration. |
| Accessibility | Labeled inputs, keyboard operability, visible focus, semantic progress/status, reduced motion. Target WCAG 2.2 AA; formal audit remains future work. |
| Reliability | Detect and label upstream blocks. Never promise universal availability. Depend on maintained extractor updates rather than a custom reverse-engineered downloader. |

## 8. Job-state contract

`queued → downloading → processing → verifying → completed`

Processing can be skipped when no merge/conversion is needed. Active states can become Failed or Cancelled. A restart turns active records into Interrupted. Failed/Cancelled/Interrupted can return to Queued through explicit retry. Terminal files expire to Expired. Expired jobs need a fresh inspection/job rather than retrying removed media.

Errors must avoid exposing signed stream URLs or raw subprocess paths. Distinguish unsupported input, expired inspection, unavailable exact format, access-required content, rate limiting, unsupported container, insufficient space, connection failure, and verification failure.

## 9. Verification and release gates

- Unit-test URL allowlisting and canonicalization, including hostile hostnames and credential/port inputs.
- Test source selection, audio pairing, conversion flags, HDR handling, and invalid format rejection.
- Test session enforcement, cross-origin mutation rejection, file inventory boundaries, and missing/expired inspections.
- Use real synthetic media to test FFmpeg merging/conversion/probing without relying on YouTube uptime.
- Test queue completion, cancellation, retry, restart recovery, and cleanup.
- Exercise the browser at desktop and mobile sizes: inspection, radio selection, audio mode, export options, job progress, history, and file saving.
- Attempt live inspection/download against a public test video. Record the result accurately; a provider block does not justify labeling a mock as a successful live download.
- Ship setup guide, locked dependency snapshot, source, tests, and explicit known limitations.

## 10. Product measurement

No telemetry service ships in this release. A future opt-in measurement plan should track inspection success rate, job completion rate, causes of failure, median inspection time, preparation time by output type, and verification mismatch rate. Browser file-save completion needs browser-side instrumentation and must not be inferred from server preparation alone.

Personal release acceptance: one working server startup, an operable website, successful deterministic media end-to-end checks, no high-priority security/quality regression in tests, and transparent reporting of the live upstream result.

## 11. Roadmap and tradeoffs

**Next:** dependency update notification, richer process diagnostics with secret redaction, more robust storage quotas, improved per-job size estimation, subtitle failure isolation, HDR-aware compatibility conversion, and better stream-level resume feedback.

**Later:** bounded playlists, a standalone CLI using shared logic, per-user authentication and storage isolation, Redis-backed distributed workers, owner-controlled retention/quotas, native directory export where explicitly authorized, and production deployment/monitoring.

Public hosting needs a separate implementation phase. A public URL alone does not make native download workers scalable or compliant. Creator authorization and platform permissions must both be considered; no feature in this document overrides access restrictions.

## 12. Owner inputs and handoff

No additional owner input is needed to complete this local website. Each download needs a video URL, authorization acknowledgement, and the user’s chosen video/audio format. Output-folder selection is handled by the browser. A public deployment would require the owner’s hosting/domain, expected usage, budget, and access policy. See `YOUR-INPUTS.md`.

The website contains a visible How to use section with the paste, select, prepare, and save steps. Further testing was stopped at the owner’s request; final changes are available for owner testing.

## 13. References

- [yt-dlp format selection and embedding](https://github.com/yt-dlp/yt-dlp)
- [yt-dlp external JavaScript requirements](https://github.com/yt-dlp/yt-dlp/wiki/EJS)
- [FFmpeg stream copying](https://ffmpeg.org/ffmpeg.html#Streamcopy)
- [YouTube processing and higher qualities](https://support.google.com/youtube/answer/71674?hl=en)
- [YouTube terms](https://www.youtube.com/t/terms)


## 13 November 2026 update

Implemented Auto/Standard transfer modes with bounded 4/8-connection evaluation and safe fallback, transfer throughput in MB/s and Mbps, a Vercel frontend export, exact-origin backend access, memory-only frontend Bearer authentication, and expiring direct file links. See DEPLOYMENT.md. Public multi-user accounts/quotas remain deferred.
