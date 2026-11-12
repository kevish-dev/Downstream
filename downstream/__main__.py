"""Launch the website. This is a server launcher, not a download CLI."""
import os
import uvicorn

if __name__ == "__main__":
    host = os.getenv("DOWNSTREAM_HOST", "127.0.0.1")
    if host not in {"127.0.0.1", "localhost", "::1"} and not os.getenv("DOWNSTREAM_API_KEY"):
        raise SystemExit("Set DOWNSTREAM_API_KEY before exposing the website beyond localhost.")
    uvicorn.run("downstream.app:app", host=host, port=int(os.getenv("PORT", "8765")), workers=1)

