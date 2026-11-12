# Adaptive transfer validation — 13 November 2026

Auto/Standard transfer selection, safe native fallback, and adaptive aria2 HTTP downloads are implemented. Auto tries four connections, evaluates eight for longer transfers, and returns to four unless measured throughput improves by at least 15%. Throughput is measured over a rolling window. No ISP-bandwidth guarantee is implied.

Sample: [PhoneArena Samples — Apple iPhone X 4K 60fps Sample Video](https://www.youtube.com/watch?v=rWh5_EXZZy8).

| Measurement | Earlier native run | Auto run |
| --- | --- | --- |
| Verified video | 3840×2160, 60 fps, AV1 + Opus | Same |
| File size | 75,179,704 bytes | 75,179,704 bytes |
| Preparation | 161.297 s | 167.817 s |
| Median observed throughput | 0.453 MB/s | 0.530 MB/s |
| Peak observed throughput | 2.225 MB/s | 0.669 MB/s |
| Local file delivery | 0.153 s | 0.156 s |
| Full decode | Passed | Passed |
| MP3 preparation | 5.676 s | 10.911 s |

**No overall speedup was demonstrated.** Auto had a higher median transfer speed but took approximately 6.5 seconds longer overall. These were sequential runs at different times, not a controlled network-capacity comparison. Standard mode may be faster for some sources. The Auto run used real aria2 connections and reverted to four after its eight-connection trial. The audio source was smaller than 4 MiB and correctly used native downloading.

Both completed files passed full FFmpeg decoding and authenticated attachment delivery. The 4K job also returned its thumbnail and metadata. 42 automated checks passed, including adaptive decisions, cancellation/retry/restart, media verification, sessions, allowed frontend origins, signed file links, and safe removal of sparse partials before native fallback. The Vercel frontend build and JavaScript syntax checks passed. No browser/computer-use automation was performed. Docker was not built and no public deployment was executed.

See DEPLOYMENT.md for Vercel frontend plus persistent Docker backend setup. All users of a shared access key share one workspace; public multi-user isolation remains outside this release.
