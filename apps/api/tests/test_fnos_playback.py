import shutil
import subprocess
import time

import pytest

from app import fnos_playback as video
from app.fnos_main import app
from test_fnos_jobs import home
from test_fnos_quality import wall
from test_fnos_library import LOCAL, PLAY, add, media, run


def test_codec_selection():
    streams = {"video": {"codec_name": "h264", "pix_fmt": "yuv420p"}, "audio": {"codec_name": "aac"}}
    assert video._codecs(streams, False) == ["-c:v", "copy", "-c:a", "copy"]
    streams["audio"]["codec_name"] = "dts"
    assert video._codecs(streams, False)[:4] == ["-c:v", "copy", "-c:a", "aac"]
    streams["video"]["codec_name"] = "hevc"
    assert "libx264" in video._codecs(streams, False)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires FFmpeg")
def test_real_conversion_stream_and_release(media, wall):
    path = media[0] / "样片 (2026).avi"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=160x90:d=0.5",
                    "-c:v", "mpeg4", str(path)], check=True)
    original = path.read_bytes()
    run(add(wall))
    movie = wall.get(LOCAL).json()["items"][0]
    body = {"id": movie["id"], "convert": True}
    token = wall.post(LOCAL + "/play", headers=PLAY, json=body).json()["token"]
    for _ in range(100):
        state = wall.get(LOCAL + "/status/" + token).json()
        if state["status"] != "pending":
            break
        time.sleep(.1)
    assert state["status"] == "ready", state
    url = LOCAL + "/video/" + token
    assert wall.get(url, headers={"range": "bytes=4-7"}).content == b"ftyp"
    output = app.state.local_playback.tickets[token].output
    assert wall.post(LOCAL + "/stop", headers=PLAY, json={"token": token}).is_success
    assert not output.exists() and path.read_bytes() == original
    assert wall.get(url).status_code == 403
