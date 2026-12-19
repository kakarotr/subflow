from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.asr import cloud as cloud_module
from app.asr.cloud import CloudASRError, CloudASRProvider
from app.pipeline.cancellation import TaskCancellationToken, TaskCancelledError


class _FakeTranscriptionsAPI:
    """记录每次云端识别请求参数并按预设序列返回响应的测试替身。"""

    def __init__(self, responses: list[Any], on_call: Any | None = None) -> None:
        self._responses = list(responses)
        self._on_call = on_call
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        audio_file = kwargs["file"]
        # 记录文件名与是否可读，验证传入的是带扩展名的打开二进制句柄
        self.calls.append(
            {
                "filename": Path(audio_file.name).name,
                "size": len(audio_file.read()),
                "model": kwargs["model"],
                "language": kwargs["language"],
                "response_format": kwargs["response_format"],
                "timestamp_granularities": kwargs["timestamp_granularities"],
                "temperature": kwargs["temperature"],
            }
        )
        if self._on_call is not None:
            self._on_call(len(self.calls))
        return self._responses.pop(0)


def _make_fake_client(responses: list[Any], on_call: Any | None = None) -> Any:
    """构造仅暴露 audio.transcriptions.create 接口的最小 OpenAI 客户端替身。"""
    transcriptions = _FakeTranscriptionsAPI(responses, on_call=on_call)
    return SimpleNamespace(audio=SimpleNamespace(transcriptions=transcriptions))


def test_cloud_provider_fails_fast_when_config_missing() -> None:
    """验证缺少云端 ASR 必填配置时初始化立即报错。"""
    with pytest.raises(ValueError, match="ASR_CLOUD_API_KEY"):
        CloudASRProvider(base_url="https://api.groq.com/openai/v1", api_key="", model="whisper")

    with pytest.raises(ValueError, match="ASR_CLOUD_BASE_URL"):
        CloudASRProvider(base_url="", api_key="secret", model="whisper")

    with pytest.raises(ValueError, match="ASR_CLOUD_MODEL"):
        CloudASRProvider(base_url="https://api.groq.com/openai/v1", api_key="secret", model="")


def test_cloud_provider_transcribes_small_audio_converts_ms_and_filters_blanks(
    tmp_path: Path,
) -> None:
    """验证小音频直传参数、秒到毫秒精确换算、空白片段过滤及 1-based 连续序号。"""
    audio_path = tmp_path / "clip.wav"
    audio_path.write_bytes(b"small-audio-bytes")

    fake_response = SimpleNamespace(
        segments=[
            SimpleNamespace(start=0.52, end=3.18, text="  Buonasera a tutti.  "),
            SimpleNamespace(start=3.20, end=4.00, text="   "),
            SimpleNamespace(start=4.125, end=6.876, text="Benvenuti a Roma."),
        ]
    )
    fake_client = _make_fake_client([fake_response])
    provider = CloudASRProvider(
        model="whisper-large-v3",
        client=fake_client,
        max_upload_bytes=1024,
    )

    progress_updates: list[float] = []
    segments = provider.transcribe(audio_path, language="it", on_progress=progress_updates.append)

    assert len(fake_client.audio.transcriptions.calls) == 1
    call = fake_client.audio.transcriptions.calls[0]
    assert call == {
        "filename": "clip.wav",
        "size": len(b"small-audio-bytes"),
        "model": "whisper-large-v3",
        "language": "it",
        "response_format": "verbose_json",
        "timestamp_granularities": ["word", "segment"],
        "temperature": 0.0,
    }
    assert progress_updates == [1.0]
    assert [seg.model_dump() for seg in segments] == [
        {
            "seq": 1,
            "start_ms": 520,
            "end_ms": 3180,
            "source_text": "Buonasera a tutti.",
            "translated_text": None,
        },
        {
            "seq": 2,
            "start_ms": 4125,
            "end_ms": 6876,
            "source_text": "Benvenuti a Roma.",
            "translated_text": None,
        },
    ]


def test_cloud_provider_chunks_large_audio_at_silence_and_restores_global_timestamps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证超限长音频优先按静音中点切片，并叠加各片偏移准确还原全局毫秒时间戳。"""
    audio_path = tmp_path / "movie.wav"
    audio_path.write_bytes(b"x" * 2048)

    # 总时长 30 分钟；静音中点在 15 分钟（900_000ms），位于 [10m, 20m] 窗口内
    monkeypatch.setattr(cloud_module, "probe_media_duration_ms", lambda _p: 30 * 60 * 1000)

    def fake_ffmpeg(cmd: list[str], cancel_token: Any = None) -> tuple[int, str]:
        if "silencedetect=noise=-35dB:d=0.5" in cmd:
            return (
                0,
                "[silencedetect @ 0x1] silence_start: 899.5\n"
                "[silencedetect @ 0x1] silence_end: 900.5 | silence_duration: 1.0\n",
            )
        Path(cmd[-1]).write_bytes(b"compressed-mp3-chunk")
        return 0, ""

    monkeypatch.setattr(cloud_module, "_run_cancellable_ffmpeg", fake_ffmpeg)

    responses = [
        SimpleNamespace(
            segments=[SimpleNamespace(start=1.5, end=4.0, text="Prima battuta.")],
        ),
        SimpleNamespace(
            segments=[SimpleNamespace(start=2.25, end=5.75, text="Seconda battuta.")],
        ),
    ]
    fake_client = _make_fake_client(responses)
    provider = CloudASRProvider(
        model="whisper-large-v3",
        client=fake_client,
        max_upload_bytes=1024,
    )

    work_dir = tmp_path / "work"
    progress_updates: list[float] = []
    segments = provider.transcribe(
        audio_path,
        language="it",
        work_dir=work_dir,
        on_progress=progress_updates.append,
    )

    assert [call["filename"] for call in fake_client.audio.transcriptions.calls] == [
        "chunk_000.mp3",
        "chunk_001.mp3",
    ]
    assert progress_updates == [0.5, 1.0]
    assert [(seg.seq, seg.start_ms, seg.end_ms, seg.source_text) for seg in segments] == [
        (1, 1_500, 4_000, "Prima battuta."),
        (2, 902_250, 905_750, "Seconda battuta."),
    ]


def test_cloud_provider_falls_back_to_fixed_duration_and_bisects_oversize_chunk(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证无静音点时按固定时长兜底切分，且单个切片仍超限时自动二分重切。"""
    audio_path = tmp_path / "noisy.wav"
    audio_path.write_bytes(b"x" * 2048)

    # 总时长 25 分钟且无静音点 -> 初始规划 [0, 20m], [20m, 25m]
    # 首片故意超限，触发自动二分为 [0, 10m], [10m, 20m]
    monkeypatch.setattr(cloud_module, "probe_media_duration_ms", lambda _p: 25 * 60 * 1000)

    def fake_ffmpeg(cmd: list[str], cancel_token: Any = None) -> tuple[int, str]:
        if "silencedetect=noise=-35dB:d=0.5" in cmd:
            return 0, ""
        dur_sec = float(cmd[cmd.index("-t") + 1])
        size = 2000 if dur_sec > 900 else 500
        Path(cmd[-1]).write_bytes(b"m" * size)
        return 0, ""

    monkeypatch.setattr(cloud_module, "_run_cancellable_ffmpeg", fake_ffmpeg)

    responses = [
        SimpleNamespace(segments=[SimpleNamespace(start=1.0, end=2.0, text="Uno.")]),
        SimpleNamespace(segments=[SimpleNamespace(start=1.0, end=2.0, text="Due.")]),
        SimpleNamespace(segments=[SimpleNamespace(start=1.0, end=2.0, text="Tre.")]),
    ]
    fake_client = _make_fake_client(responses)
    provider = CloudASRProvider(
        model="whisper-large-v3",
        client=fake_client,
        max_upload_bytes=1024,
    )

    segments = provider.transcribe(audio_path, language="it")

    assert [(seg.seq, seg.start_ms, seg.end_ms, seg.source_text) for seg in segments] == [
        (1, 1_000, 2_000, "Uno."),
        (2, 601_000, 602_000, "Due."),
        (3, 1_201_000, 1_202_000, "Tre."),
    ]


def test_cloud_provider_cancels_between_chunks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证切片边界响应取消令牌，中止后续切片的云端 API 请求。"""
    audio_path = tmp_path / "movie.wav"
    audio_path.write_bytes(b"x" * 2048)
    monkeypatch.setattr(cloud_module, "probe_media_duration_ms", lambda _p: 30 * 60 * 1000)

    def fake_ffmpeg(cmd: list[str], cancel_token: Any = None) -> tuple[int, str]:
        if "silencedetect=noise=-35dB:d=0.5" in cmd:
            return 0, ""
        Path(cmd[-1]).write_bytes(b"compressed-mp3-chunk")
        return 0, ""

    monkeypatch.setattr(cloud_module, "_run_cancellable_ffmpeg", fake_ffmpeg)

    token = TaskCancellationToken("task-cloud-cancel")

    def cancel_after_first(call_count: int) -> None:
        if call_count == 1:
            token.cancel()

    responses = [
        SimpleNamespace(segments=[SimpleNamespace(start=1.0, end=2.0, text="Uno.")]),
        SimpleNamespace(segments=[SimpleNamespace(start=1.0, end=2.0, text="Due.")]),
    ]
    fake_client = _make_fake_client(responses, on_call=cancel_after_first)
    provider = CloudASRProvider(
        model="whisper-large-v3",
        client=fake_client,
        max_upload_bytes=1024,
    )

    with pytest.raises(TaskCancelledError):
        provider.transcribe(audio_path, language="it", cancel_token=token)

    assert len(fake_client.audio.transcriptions.calls) == 1


def test_cloud_provider_raises_when_audio_missing(tmp_path: Path) -> None:
    """验证音频文件不存在时抛出 CloudASRError。"""
    provider = CloudASRProvider(model="whisper-large-v3", client=_make_fake_client([]))
    with pytest.raises(CloudASRError, match="待识别音频文件不存在"):
        provider.transcribe(tmp_path / "missing.wav")
