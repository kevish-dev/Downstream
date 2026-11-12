# Downstream API

The frontend and API share an origin. Browser requests use the HTTP-only `downstream_session` cookie. Automated clients may use `Authorization: Bearer <DOWNSTREAM_API_KEY>`. The single shared key has access to all jobs in the instance. Cross-origin browser writes are rejected.

## Endpoints

| Method | Path | Contract |
| --- | --- | --- |
| GET | `/` | Website; issues a local session on loopback when no explicit key is configured. |
| POST | `/api/session` | `{ "key": "configured access key" }`; establishes session or returns 401. |
| GET | `/api/health` | Dependency availability/version and instance limits. |
| POST | `/api/inspect` | `{ "url": "https://www.youtube.com/watch?v=..." }`; returns normalized metadata and `inspection_id`. |
| POST | `/api/jobs` | Validated selection below; 202 with new job. |
| GET | `/api/jobs` | `{ "jobs": [...] }`, newest first. |
| GET | `/api/jobs/{id}` | Current job with status, transfer information, verification and artifacts. |
| POST | `/api/jobs/{id}/cancel` | Cancel queued/active job. Terminal jobs are unchanged. |
| POST | `/api/jobs/{id}/retry` | Retry failed/cancelled/interrupted job. Reject while prior attempt is still stopping. |
| DELETE | `/api/jobs/{id}` | 204 after removing a terminal job and its temporary files. |
| GET | `/api/jobs/{id}/files/{index}` | Attachment by inventory index. Only completed, present artifacts are accessible. |
| GET | `/guide` | Plain-text setup guide. |

All `/api/*` endpoints except session creation require authentication. Error shape is `{ "detail": "Actionable message" }`; validation errors can use FastAPI's structured detail array. Expected statuses include 400 selection/input failure, 401 authentication, 403 cross-origin, 404 missing job/file, 409 not ready, 410 expired inspection/file, 422 schema failure, and 429 limits.

## Create-job body

```json
{
  "inspection_id": "ID returned by /api/inspect",
  "mode": "video",
  "format_id": "exact video format ID from this inspection",
  "audio_id": "exact audio format ID when video has no audio",
  "output": "mkv",
  "metadata": true,
  "thumbnail": false,
  "subtitle": null,
  "rights_confirmed": true
}
```

For audio mode, `format_id` is an audio-only format, `audio_id` is ignored, and output is `original`, `mp3`, `m4a`, `opus`, `flac`, or `wav`. Video outputs are `mkv`, `mp4`, `webm`, and `mp4-h264`. A caption selection is an exact `subtitles[].id`, such as `manual:en` or `auto:en`, returned by inspection. Do not hardcode IDs.

Inspection includes `best_video_id`, `best_audio_id`, all normalized `formats`, caption selections, and an expiry of 900 seconds. Signed media URLs are excluded. Format sizes can be null or estimates and describe individual streams rather than a merged final file.

## Progress

`progress` is a percentage for the current stream. `downloaded`, `total`, `speed`, and `eta` come from the active transfer and may be absent/unknown. Video and audio may download sequentially, resetting this meter. `completed` is only assigned after ffprobe verification. Do not infer completion from 100% transfer progress.

## File requests

Use the job's artifact index, never its filename as a path parameter. Attachment filenames are supplied by the server. Standard byte-range handling is supplied by Starlette FileResponse. Temporary storage cleanup can make an artifact unavailable after expiry.
