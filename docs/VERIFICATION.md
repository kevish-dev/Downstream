# Delivery notes

Date: 12 November 2026.

The owner requested that further testing and browser automation stop so they can test the product themselves. No additional testing was performed after that instruction. The final How to use section was added after that instruction and has not been browser-tested.

## Checks completed before that instruction

- Python source compilation and JavaScript syntax checking passed.
- 36 automated checks passed for input validation, selection, audio export arguments, HDR conversion rejection, sessions/origin/host protection, real media verification, queue cancellation/retry, restart handling, temporary cleanup, attachment delivery, and byte-range requests.
- An additional queued-cancellation regression check was added afterward but before the owner's stop instruction. Do not treat it as independently validated in this report.
- Real inspection of Blender's public Big Buck Bunny video returned 54 available streams, including a 4K 60 fps video representation.
- A complete real download selected format 160 (144p30 video) and format 139 (audio), merged them into MKV, and verified a 256×144, 30 fps H.264 video stream with AAC audio. Finished size: 8,116,637 bytes. This verifies the actual network/download/merge path; a full 4K download was not performed.
- The completed file was served successfully with a byte-range response and saved by an actual Chromium browser through the website's Save file link.
- Desktop and mobile layout checks passed at 1440 px and 390 px widths without horizontal page overflow or JavaScript page errors.
- Format-picker UI checks used a replay of the real inspection metadata. The replay was confined to the development browser; the delivered app contains no sample extraction fallback or mock download mode.
- A subsequent live inspection attempt failed after the earlier successful requests. Upstream access can vary. The app shows a failure instead of substituting sample formats.
- The project-local runtime was installed successfully in `~/Downloads/VS stuff/downstream/.venv`.

## Limits

- Every live video, codec combination, subtitle language, and export has not been tested. Selection logic is covered; broad real-world validation remains for the owner.
- Docker configuration is provided but was not built in this session.
- Final documentation, the How to use section, and final source synchronization were completed without further testing at the owner's request.
- The website runs locally. It has not been deployed as a public multi-user service. The standalone download CLI is deferred.
- Browser save location remains under the user's browser settings. A website cannot silently select an arbitrary folder on the user's system.

## 13 November 2026: adaptive download and deployment update

The owner subsequently authorized implementing the speed changes and preparing deployment. 42 automated checks pass, including adaptive four/eight connection decisions, safe native fallback with sparse partials, worker selection, cross-origin authentication, and signed file delivery. The Vercel static frontend build and JavaScript syntax checks pass. No computer-use automation was used for this update. A real 4K60 benchmark is recorded in SPEED-UPDATE.md. Docker and an actual Vercel/cloud backend deployment were not executed.
