import io
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from app.pipeline import audio as audio_module
from app.pipeline.audio import (
    AudioExtractionError,
    FfmpegNotFoundError,
    extract_audio_track,
    probe_media_duration_ms,
)
from app.pipeline.cancellation import TaskCancellationToken, TaskCancelledError


class _FakePopen:
    """模拟最小 Popen 行为，用于验证 ffmpeg 参数、进度解析与错误输出。"""

    def __init__(
        self,
        *,
        stdout_text: str = "",
        stderr_text: str = "",
        returncode: int = 0,
        output_file: Path | None = None,
        output_bytes: bytes = b"RIFF-fake-wav",
    ) -> None:
        self.stdout = io.StringIO(stdout_text)
        self.stderr = io.StringIO(stderr_text)
        self._returncode = returncode
        self._done = False
        self._output_file = output_file
        self._output_bytes = output_bytes

    def __enter__(self) -> "_FakePopen":
        return self

    def __exit__(self, *_args: object) -> None:
        self.stdout.close()
        self.stderr.close()

    def poll(self) -> int | None:
        return self._returncode if self._done else None

    def wait(self, timeout: float | None = None) -> int:
        self._done = True
        if self._returncode == 0 and self._output_file is not None and self._output_bytes:
            self._output_file.write_bytes(self._output_bytes)
        return self._returncode

    def terminate(self) -> None:
        self._done = True

    def kill(self) -> None:
        self._done = True


def _create_dummy_video(tmp_path: Path, name: str = "roma.mkv") -> Path:
    """在临时目录中创建占位视频文件。"""
    video = tmp_path / name
    video.write_bytes(b"fake-video")
    return video


@pytest.mark.parametrize(
    ("track_index", "expected_map"),
    [
        (2, "0:2"),
        (None, "0:a:0"),
    ],
)
def test_extract_audio_track_builds_16k_mono_command_and_reports_progress(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    track_index: int | None,
    expected_map: str,
) -> None:
    """验证提取命令正确映射音轨索引、输出 16kHz 单声道 WAV，并按整数百分比去重上报进度。"""
    video = _create_dummy_video(tmp_path)
    output_wav = tmp_path / "tmp" / "audio.wav"
    captured_cmd: list[str] = []

    monkeypatch.setattr(audio_module, "probe_media_duration_ms", lambda _p: 10_000)

    def fake_popen(cmd: list[str], **_kwargs: Any) -> _FakePopen:
        captured_cmd.extend(cmd)
        # 模拟 N/A、负值、重复百分比以及 progress=end 边界
        stdout_text = "\n".join(
            [
                "out_time_us=N/A",
                "out_time_us=-1000",
                "out_time_us=2500000",
                "out_time_us=2510000",
                "out_time_us=7500000",
                "progress=end",
            ]
        )
        return _FakePopen(stdout_text=stdout_text, output_file=output_wav)

    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    progress_updates: list[float] = []
    result = extract_audio_track(
        video,
        output_wav,
        track_index=track_index,
        on_progress=progress_updates.append,
    )

    assert result == output_wav
    assert output_wav.is_file()
    assert captured_cmd[:5] == ["ffmpeg", "-y", "-nostdin", "-v", "error"]
    assert captured_cmd[captured_cmd.index("-map") + 1] == expected_map
    assert captured_cmd[captured_cmd.index("-ac") + 1] == "1"
    assert captured_cmd[captured_cmd.index("-ar") + 1] == "16000"
    assert captured_cmd[captured_cmd.index("-c:a") + 1] == "pcm_s16le"
    assert progress_updates == [0.25, 0.75, 1.0]


def test_extract_audio_track_terminates_subprocess_on_cancel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证提取过程中收到取消信号会中止运行中的子进程并抛出 TaskCancelledError。"""
    video = _create_dummy_video(tmp_path)
    output_wav = tmp_path / "audio.wav"
    token = TaskCancellationToken("task-extract-cancel")
    real_popen = subprocess.Popen
    spawned: list[subprocess.Popen[Any]] = []

    def fake_popen(_cmd: list[str], **kwargs: Any) -> subprocess.Popen[Any]:
        proc = real_popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            **kwargs,
        )
        spawned.append(proc)
        return proc

    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    timer = threading.Timer(0.1, token.cancel)
    timer.start()
    try:
        with pytest.raises(TaskCancelledError):
            extract_audio_track(video, output_wav, track_index=1, cancel_token=token)
    finally:
        timer.cancel()

    assert len(spawned) == 1
    assert spawned[0].poll() is not None


def test_extract_audio_track_raises_immediately_when_precancelled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证取消令牌已置位时不启动 ffmpeg 子进程并直接抛出 TaskCancelledError。"""
    video = _create_dummy_video(tmp_path)
    token = TaskCancellationToken("task-precancelled")
    token.cancel()

    popen_called = False

    def spy_popen(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal popen_called
        popen_called = True
        raise AssertionError("不应调用 subprocess.Popen")

    monkeypatch.setattr(subprocess, "Popen", spy_popen)

    with pytest.raises(TaskCancelledError):
        extract_audio_track(video, tmp_path / "audio.wav", cancel_token=token)

    assert not popen_called


def test_extract_audio_track_raises_when_source_missing(tmp_path: Path) -> None:
    """验证源视频不存在时抛出 AudioExtractionError。"""
    with pytest.raises(AudioExtractionError, match="视频文件不存在"):
        extract_audio_track(tmp_path / "missing.mkv", tmp_path / "audio.wav")


def test_extract_audio_track_raises_when_ffmpeg_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证系统未安装 ffmpeg 时抛出 FfmpegNotFoundError。"""
    video = _create_dummy_video(tmp_path)

    def missing_popen(*_args: Any, **_kwargs: Any) -> Any:
        raise FileNotFoundError("ffmpeg not found")

    monkeypatch.setattr(subprocess, "Popen", missing_popen)

    with pytest.raises(FfmpegNotFoundError, match="未检测到 ffmpeg"):
        extract_audio_track(video, tmp_path / "audio.wav")


def test_extract_audio_track_raises_with_stderr_on_nonzero_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 ffmpeg 返回非零退出码时抛出携带 stderr 详情的 AudioExtractionError。"""
    video = _create_dummy_video(tmp_path)
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_args, **_kwargs: _FakePopen(returncode=1, stderr_text="Stream map 0:9 matches no"),
    )

    with pytest.raises(AudioExtractionError, match="Stream map 0:9 matches no"):
        extract_audio_track(video, tmp_path / "audio.wav", track_index=9)


def test_extract_audio_track_raises_when_output_empty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 ffmpeg 退出码为 0 但未生成有效音频文件时抛出 AudioExtractionError。"""
    video = _create_dummy_video(tmp_path)
    output_wav = tmp_path / "audio.wav"
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_args, **_kwargs: _FakePopen(
            returncode=0,
            output_file=output_wav,
            output_bytes=b"",
        ),
    )

    with pytest.raises(AudioExtractionError, match="未生成有效音频文件"):
        extract_audio_track(video, output_wav)


def test_probe_media_duration_ms_parses_seconds_and_handles_invalid_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证媒体总时长探测能正确转换为毫秒并在异常输出时优雅回退为 None。"""
    video = _create_dummy_video(tmp_path)

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess([], 0, stdout="123.456\n", stderr=""),
    )
    assert probe_media_duration_ms(video) == 123_456

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess([], 0, stdout="N/A\n", stderr=""),
    )
    assert probe_media_duration_ms(video) is None
