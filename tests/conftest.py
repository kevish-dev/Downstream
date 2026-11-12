import subprocess
import pytest


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    folder = tmp_path_factory.mktemp("media")
    video = folder / "fixture.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=30",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "1",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(video)], check=True)
    return video


@pytest.fixture
def info():
    return {"video_id":"BaW_jenozKc", "title":"Test video", "uploader":"Test channel", "duration":1,
            "thumbnail":None, "best_video_id":"v1", "best_audio_id":"a1", "subtitles":[{"id":"manual:en", "language":"en", "source":"manual"}],
            "formats":[
                {"id":"v1", "kind":"video", "has_audio":False, "height":180, "width":320, "fps":30,
                 "ext":"mp4", "vcodec":"avc1", "acodec":"none", "size":1000,"dynamic_range":"SDR"},
                {"id":"a1", "kind":"audio", "has_audio":True, "acodec":"mp4a.40.2", "vcodec":"none", "ext":"m4a", "size":500, "bitrate":128},
            ]}

