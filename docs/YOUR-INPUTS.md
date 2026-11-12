# What input is needed from you?

## To complete the local website

**Nothing further is required from you.** The website source, installed local Python environment, launcher, PRD, and setup guide are provided. The website includes its own How to use section. The standalone CLI is deferred as requested.

## Each time you download

1. **A YouTube video link.** Public watch links, youtu.be links, Shorts, and processed livestream recordings are supported when accessible to the engine.
2. **Authorization to save it.** Confirm that you have permission in the website before preparing the download. Platform terms also apply.
3. **Your output choice.** Video or audio; specific quality or Best available; desired output format. MKV is the source-quality video default. Original audio avoids audio conversion.
4. **Optional extras.** Audio language/track, captions, thumbnail, and metadata, if available.
5. **Save location, if you want to choose it.** Your browser controls the final folder. Enable “Ask where to save each file” if desired. This is separate from the project folder in Downloads/VS stuff.

You do not need to provide a YouTube Data API key, Google password, or browser cookies for the supported public-video workflow. Some videos and networks can still be restricted by YouTube.

## Only if you later want a public website

Provide the hosting account/provider you want to use, desired domain, expected user count and download volume, storage/bandwidth budget, and access policy. Public hosting with user isolation and operational controls is a separate release. This delivery runs locally on your computer.

## How to start

Open `Downloads/VS stuff/downstream` and double-click `Start Downstream.command`. Open `http://127.0.0.1:8765/` if your browser does not open automatically. Keep the server window running while downloads prepare.


## Hosting update: 13 November 2026

The Vercel frontend export is now included. To finish an actual hosted deployment, supply a persistent Docker backend host and HTTPS hostname, your Vercel project/domain, and a shared backend access key. Set the backend URL in Vercel and explicitly allow the frontend origin on the backend. See DEPLOYMENT.md. Local use needs no hosting details.
