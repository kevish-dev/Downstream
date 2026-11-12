from copy import deepcopy
from pathlib import Path
import subprocess

import pytest
from downstream import engine
from downstream.models import DownloadRequest, UserError, canonical_url


@pytest.mark.parametrize("url", ["https://youtu.be/BaW_jenozKc", "youtube.com/watch?v=BaW_jenozKc&list=anything", "https://m.youtube.com/shorts/BaW_jenozKc", "https://www.youtube.com/live/BaW_jenozKc"])
def test_video_links_canonicalize(url):
    assert canonical_url(url) == "https://www.youtube.com/watch?v=BaW_jenozKc"


@pytest.mark.parametrize("url", ["https://youtube.com.evil.test/watch?v=BaW_jenozKc", "http://127.0.0.1/", "file:///etc/passwd", "https://user:password@youtube.com/watch?v=BaW_jenozKc", "https://youtube.com:443/watch?v=BaW_jenozKc", "https://youtube.com/playlist?list=x", "https://youtube.com/watch?v=bad"])
def test_unsafe_or_nonvideo_links_rejected(url):
    with pytest.raises(ValueError):
        canonical_url(url)


def request(**kw):
    return DownloadRequest(**({"inspection_id":"i", "format_id":"v1", "audio_id":"a1", "rights_confirmed":True}|kw))


def test_source_command_preserves_exact_streams_and_no_transcoding(info, tmp_path):
    cmd=engine.download_command(request(),info,"https://youtube.com/watch?v=BaW_jenozKc",tmp_path,100000)
    assert cmd[cmd.index("--format")+1] == "v1+a1"
    assert cmd[cmd.index("--merge-output-format")+1] == "mkv"
    assert "--recode-video" not in cmd
    assert cmd[-2] == "--"


def test_audio_only_original_does_not_extract_or_reencode(info,tmp_path):
    cmd=engine.download_command(request(mode="audio",format_id="a1",output="original"),info,"url",tmp_path,100000)
    assert cmd[cmd.index("--format")+1] == "a1"
    assert "--extract-audio" not in cmd


@pytest.mark.parametrize("output",["mp3","m4a","opus","flac","wav"])
def test_audio_export_flags(info,tmp_path,output):
    cmd=engine.download_command(request(mode="audio",format_id="a1",output=output),info,"url",tmp_path,100000)
    assert cmd[cmd.index("--audio-format")+1] == output


@pytest.mark.parametrize("override",[{"rights_confirmed":False},{"format_id":"v1/best"},{"audio_id":None},{"output":"mp3"},{"subtitle":"manual:../../etc"},{"output":"webm"}])
def test_invalid_selection_rejected(info,override):
    with pytest.raises(UserError):
        engine.validate_selection(request(**override),info)


def test_hdr_conversion_rejected(info):
    info["formats"][0]["dynamic_range"]="HDR10"
    with pytest.raises(UserError,match="tone mapping"):
        engine.validate_selection(request(output="mp4-h264"),info)


def test_muxed_stream_does_not_duplicate_audio(info,tmp_path):
    info["formats"][0]["has_audio"]=True
    cmd=engine.download_command(request(),info,"url",tmp_path,100000)
    assert cmd[cmd.index("--format")+1] == "v1"


def test_normalization_removes_signed_urls_drm_and_storyboards():
    info=engine.normalized_info({"id":"x","thumbnail":"https://evil.test/track", "formats":[
        {"format_id":"storyboard", "vcodec":"none", "acodec":"none"},
        {"format_id":"drm", "vcodec":"av01", "has_drm":True},
        {"format_id":"v", "vcodec":"vp9", "acodec":"none", "height":2160,"fps":60,"url":"secret"},
        {"format_id":"a", "vcodec":"none", "acodec":"opus", "url":"secret"}]})
    assert len(info["formats"]) == 2
    assert info["best_video_id"] == "v"
    assert info["thumbnail"] is None
    assert all("url" not in f for f in info["formats"])


def test_real_ffprobe_verification(media):
    verified=engine.verify_media(media,{"height":180,"fps":30},"video")
    assert verified["height"] == 180
    assert verified["audio_codec"] == "aac"
    with pytest.raises(UserError,match="resolution"):
        engine.verify_media(media,{"height":2160,"fps":30},"video")


def test_missing_audio_is_not_marked_verified(media,tmp_path):
    path=tmp_path/"silent.mp4"
    subprocess.run(["ffmpeg","-v","error","-i",str(media),"-an","-c:v","copy",str(path)],check=True)
    with pytest.raises(UserError,match="no audio"):
        engine.verify_media(path,{"height":180,"fps":30},"video")

