from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.endpoints.media import get_ffprobe_runner
from app.main import app
from app.pipeline.audio import (
    FfprobeNotFoundError,
    FfprobeRunner,
    FfprobeTimeoutError,
    MediaFileNotFoundError,
    MediaProbeError,
)


@pytest.fixture(autouse=True)
def clear_dependency_overrides() -> Iterator[None]:
    """确保每个测试用例结束后清理 FastAPI 依赖覆写。"""
    yield
    app.dependency_overrides.clear()


def _create_client_with_runner(runner: FfprobeRunner) -> TestClient:
    """构造覆写了 ffprobe 执行器的 FastAPI 测试客户端。"""
    app.dependency_overrides[get_ffprobe_runner] = lambda: runner
    return TestClient(app)


def test_probe_media_selects_italian_track_even_when_not_first_or_default() -> None:
    """验证多音轨场景下自动预选非首条且非容器默认的意大利语 Audio Track。"""
    captured_paths: list[Path] = []

    def fake_runner(source_path: Path) -> dict[str, Any]:
        captured_paths.append(source_path)
        return {
            "streams": [
                {
                    "index": 1,
                    "codec_name": "aac",
                    "channels": 2,
                    "disposition": {"default": 1},
                    "tags": {"LANGUAGE": "eng", "TITLE": "English Dub"},
                },
                {
                    "index": 2,
                    "codec_name": "dts",
                    "channels": 6,
                    "disposition": {"default": 0},
                    "tags": {"language": "ita", "title": "Italian Original"},
                },
                {
                    "index": 3,
                    "codec_name": "ac3",
                    "channels": 0,
                    "disposition": {"default": 0},
                    "tags": {"language": "und", "title": "   "},
                },
            ]
        }

    client = _create_client_with_runner(fake_runner)
    response = client.post("/media/probe", json={"sourcePath": "/movies/la-grande-bellezza.mkv"})

    assert response.status_code == 200
    assert captured_paths == [Path("/movies/la-grande-bellezza.mkv")]
    assert response.json() == {
        "sourcePath": "/movies/la-grande-bellezza.mkv",
        "tracks": [
            {
                "index": 1,
                "codec": "aac",
                "language": "eng",
                "title": "English Dub",
                "channels": 2,
                "isDefault": True,
            },
            {
                "index": 2,
                "codec": "dts",
                "language": "ita",
                "title": "Italian Original",
                "channels": 6,
                "isDefault": False,
            },
            {
                "index": 3,
                "codec": "ac3",
                "language": None,
                "title": None,
                "channels": None,
                "isDefault": False,
            },
        ],
        "recommendedTrackIndex": 2,
    }


def test_probe_media_prefers_default_when_multiple_italian_tracks_exist() -> None:
    """验证存在多条意大利语（it / it-IT）音轨时优先选中容器默认轨。"""

    def fake_runner(_source_path: Path) -> dict[str, Any]:
        return {
            "streams": [
                {
                    "index": 1,
                    "codec_name": "aac",
                    "channels": 2,
                    "disposition": {"default": 0},
                    "tags": {"language": "it", "title": "Director Commentary"},
                },
                {
                    "index": 2,
                    "codec_name": "ac3",
                    "channels": 6,
                    "disposition": {"default": 1},
                    "tags": {"language": "it-IT", "title": "Italian 5.1"},
                },
            ]
        }

    client = _create_client_with_runner(fake_runner)
    response = client.post("/media/probe", json={"sourcePath": "/movies/roma.mkv"})

    assert response.status_code == 200
    assert response.json()["recommendedTrackIndex"] == 2


def test_probe_media_falls_back_to_first_track_without_italian_tag() -> None:
    """验证影片无意大利语标签时兜底选中第一条 Audio Track。"""

    def fake_runner(_source_path: Path) -> dict[str, Any]:
        return {
            "streams": [
                {
                    "index": 1,
                    "codec_name": "aac",
                    "channels": 2,
                    "disposition": {"default": 0},
                    "tags": {"language": "und"},
                },
                {
                    "index": 2,
                    "codec_name": "ac3",
                    "channels": 6,
                    "disposition": {"default": 1},
                    "tags": {"language": "fra"},
                },
            ]
        }

    client = _create_client_with_runner(fake_runner)
    response = client.post("/media/probe", json={"sourcePath": "/movies/untagged.mkv"})

    assert response.status_code == 200
    assert response.json()["recommendedTrackIndex"] == 1


def test_probe_media_handles_empty_audio_streams() -> None:
    """验证无音频流的视频文件返回空列表且推荐音轨为空。"""

    def fake_runner(_source_path: Path) -> dict[str, Any]:
        return {"streams": []}

    client = _create_client_with_runner(fake_runner)
    response = client.post("/media/probe", json={"sourcePath": "/movies/silent.mp4"})

    assert response.status_code == 200
    assert response.json() == {
        "sourcePath": "/movies/silent.mp4",
        "tracks": [],
        "recommendedTrackIndex": None,
    }


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (MediaFileNotFoundError("文件不存在"), 404),
        (FfprobeNotFoundError("未检测到 ffprobe"), 503),
        (FfprobeTimeoutError("ffprobe 探测超时"), 504),
        (MediaProbeError("无法解析容器"), 422),
    ],
)
def test_probe_media_maps_probe_errors_to_http_statuses(
    error: Exception,
    expected_status: int,
) -> None:
    """验证不同探测异常被映射为对应的 HTTP 状态码。"""

    def failing_runner(_source_path: Path) -> dict[str, Any]:
        raise error

    client = _create_client_with_runner(failing_runner)
    response = client.post("/media/probe", json={"sourcePath": "/movies/broken.mkv"})

    assert response.status_code == expected_status
    assert response.json()["detail"] == str(error)


def test_probe_media_rejects_blank_source_path() -> None:
    """验证纯空白路径返回 400 且不触发 ffprobe。"""
    called = False

    def fake_runner(_source_path: Path) -> dict[str, Any]:
        nonlocal called
        called = True
        return {"streams": []}

    client = _create_client_with_runner(fake_runner)
    response = client.post("/media/probe", json={"sourcePath": "   "})

    assert response.status_code == 400
    assert not called
