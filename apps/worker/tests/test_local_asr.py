import importlib
import importlib.util
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.config import Settings
from app.pipeline.cancellation import TaskCancellationToken, TaskCancelledError

GPU_MODULES = ("torch", "torchaudio", "demucs", "whisperx", "faster_whisper")


def _make_fake_torch(*, cuda_available: bool = True) -> tuple[Any, dict[str, int]]:
    """构造仅包含 cuda 显存清理接口的最小 torch 测试替身。"""
    counters = {"empty_cache": 0}

    def empty_cache() -> None:
        counters["empty_cache"] += 1

    fake_cuda = SimpleNamespace(
        is_available=lambda: cuda_available,
        empty_cache=empty_cache,
    )
    return SimpleNamespace(cuda=fake_cuda), counters


def _make_fake_whisperx(
    *,
    transcribe_segments: list[dict[str, Any]],
    aligned_segments: list[dict[str, Any]],
    calls: dict[str, Any],
    on_after_transcribe: Any | None = None,
) -> Any:
    """构造记录调用参数的最小 whisperx 测试替身。"""

    def load_audio(path: str) -> str:
        calls["load_audio"] = path
        return f"audio-array:{path}"

    class _FakeModel:
        def transcribe(self, audio: Any, *, language: str = "it") -> dict[str, Any]:
            calls["transcribe"] = {"audio": audio, "language": language}
            if on_after_transcribe is not None:
                on_after_transcribe()
            return {"segments": transcribe_segments, "language": language}

    def load_model(
        model_name: str,
        device: str,
        *,
        compute_type: str,
        language: str,
        vad_method: str,
    ) -> _FakeModel:
        calls["load_model"] = {
            "model": model_name,
            "device": device,
            "compute_type": compute_type,
            "language": language,
            "vad_method": vad_method,
        }
        return _FakeModel()

    def load_align_model(*, language_code: str, device: str) -> tuple[str, dict[str, str]]:
        calls["load_align_model"] = {"language_code": language_code, "device": device}
        return "align-model", {"lang": language_code}

    def align(
        segments: list[dict[str, Any]],
        align_model: Any,
        metadata: Any,
        audio: Any,
        device: str,
        *,
        return_char_alignments: bool = False,
    ) -> dict[str, Any]:
        calls["align"] = {
            "segments": segments,
            "align_model": align_model,
            "metadata": metadata,
            "audio": audio,
            "device": device,
            "return_char_alignments": return_char_alignments,
        }
        return {"segments": aligned_segments}

    return SimpleNamespace(
        load_audio=load_audio,
        load_model=load_model,
        load_align_model=load_align_model,
        align=align,
    )


def test_settings_defaults_and_overrides_asr_compute_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 Settings 默认 asr_compute_type 为 float16 且支持环境变量覆盖。"""
    monkeypatch.delenv("ASR_COMPUTE_TYPE", raising=False)
    default_settings = Settings(_env_file=None)
    assert default_settings.asr_compute_type == "float16"
    assert default_settings.asr_model == "large-v3"
    assert default_settings.asr_device == "cuda"
    assert default_settings.enable_vocal_separation is True

    monkeypatch.setenv("ASR_COMPUTE_TYPE", "int8")
    overridden = Settings(_env_file=None)
    assert overridden.asr_compute_type == "int8"


def test_local_provider_creation_does_not_import_gpu_modules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证导入 app.asr.local 与创建 LocalASRProvider 时不触发任何 GPU 库导入。"""
    for mod in GPU_MODULES:
        monkeypatch.delitem(sys.modules, mod, raising=False)

    factory_module = importlib.import_module("app.asr.factory")
    local_module = importlib.import_module("app.asr.local")

    provider = factory_module.create_asr_provider("local")
    assert isinstance(provider, local_module.LocalASRProvider)
    assert provider.requires_audio_extraction is True
    assert provider.enable_vocal_separation is factory_module.settings.enable_vocal_separation

    overridden = factory_module.create_asr_provider("local", enable_vocal_separation=False)
    assert isinstance(overridden, local_module.LocalASRProvider)
    assert overridden.enable_vocal_separation is False

    for mod in GPU_MODULES:
        assert mod not in sys.modules


def test_local_provider_raises_when_audio_missing(tmp_path: Path) -> None:
    """验证待识别音频不存在时抛出 LocalASRError。"""
    from app.asr.local import LocalASRError, LocalASRProvider

    provider = LocalASRProvider(enable_vocal_separation=False)
    with pytest.raises(LocalASRError, match="待识别音频文件不存在"):
        provider.transcribe(tmp_path / "missing.wav")


def test_local_provider_reports_missing_gpu_deps_with_sync_hint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证未安装 local-gpu 依赖时延迟导入失败并给出 sync:gpu 安装指引。"""
    from app.asr.local import LocalASRError, LocalASRProvider

    audio_path = tmp_path / "audio.wav"
    audio_path.write_bytes(b"fake-wav")

    for mod in ("torch", "whisperx"):
        monkeypatch.setitem(sys.modules, mod, None)

    provider = LocalASRProvider(enable_vocal_separation=False)
    with pytest.raises(LocalASRError, match=r"pnpm --filter @subflow/worker sync:gpu"):
        provider.transcribe(audio_path, language="it")


def test_local_provider_runs_whisperx_silero_align_and_releases_cuda_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证关闭人声分离时直传原音轨给 WhisperX，完成意大利语词级对齐并释放显存。"""
    from app.asr.local import LocalASRProvider

    audio_path = tmp_path / "movie.wav"
    audio_path.write_bytes(b"fake-wav")

    fake_torch, torch_counters = _make_fake_torch(cuda_available=True)
    calls: dict[str, Any] = {}
    fake_whisperx = _make_fake_whisperx(
        transcribe_segments=[
            {"start": 0.5, "end": 3.0, "text": "Buonasera Roma!"},
        ],
        aligned_segments=[
            {
                "start": 0.52,
                "end": 3.18,
                "text": "  Buonasera Roma!  ",
                "words": [
                    {"word": "Buonasera", "start": 0.52, "end": 1.45},
                    {"word": "Roma!", "start": 1.60, "end": 3.18},
                ],
            },
            {"start": 3.2, "end": 4.0, "text": "   "},
            {
                "start": 5.0,
                "end": 8.0,
                "text": "Nel 1960 a Roma.",
                "words": [
                    {"word": "Nel", "start": 5.0, "end": 5.4},
                    {"word": "1960"},
                    {"word": "a", "start": 6.2, "end": 6.4},
                    {"word": "Roma.", "start": 6.5, "end": 8.0},
                ],
            },
            {
                "start": 9.0,
                "end": 10.5,
                "text": "Ciao.",
            },
        ],
        calls=calls,
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "whisperx", fake_whisperx)

    progress_updates: list[float] = []
    stage_updates: list[str] = []
    provider = LocalASRProvider(
        model="large-v3",
        device="cuda",
        compute_type="float16",
        enable_vocal_separation=False,
    )

    segments = provider.transcribe(
        audio_path,
        language="it",
        on_progress=progress_updates.append,
        on_stage=stage_updates.append,
    )

    assert calls["load_audio"] == str(audio_path)
    assert calls["load_model"] == {
        "model": "large-v3",
        "device": "cuda",
        "compute_type": "float16",
        "language": "it",
        "vad_method": "silero",
    }
    assert calls["transcribe"] == {"audio": f"audio-array:{audio_path}", "language": "it"}
    assert calls["load_align_model"] == {"language_code": "it", "device": "cuda"}
    assert calls["align"]["device"] == "cuda"
    assert calls["align"]["return_char_alignments"] is False
    # 转录模型释放一次 + 对齐模型释放一次
    assert torch_counters["empty_cache"] == 2
    assert progress_updates == sorted(progress_updates)
    assert progress_updates[-1] == 1.0
    assert len(stage_updates) >= 2

    assert [(s.seq, s.start_ms, s.end_ms, s.source_text) for s in segments] == [
        (1, 520, 3180, "Buonasera Roma!"),
        (2, 5000, 8000, "Nel 1960 a Roma."),
        (3, 9000, 10500, "Ciao."),
    ]
    assert segments[0].words is not None
    assert [(w.word, w.start_ms, w.end_ms) for w in segments[0].words] == [
        ("Buonasera", 520, 1450),
        ("Roma!", 1600, 3180),
    ]
    # 缺失时间戳的数字词 "1960" 应基于相邻词边界插值保留，避免长句切分丢失原文
    assert segments[1].words is not None
    assert [w.word for w in segments[1].words] == ["Nel", "1960", "a", "Roma."]
    assert segments[1].words[1].start_ms == 5400
    assert segments[1].words[1].end_ms == 6200
    assert segments[2].words is None


def test_local_provider_skips_alignment_when_asr_returns_empty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 ASR 未识别到任何片段时跳过加载对齐模型并直接返回空列表。"""
    from app.asr.local import LocalASRProvider

    audio_path = tmp_path / "silent.wav"
    audio_path.write_bytes(b"fake-wav")

    fake_torch, torch_counters = _make_fake_torch(cuda_available=True)
    calls: dict[str, Any] = {}
    fake_whisperx = _make_fake_whisperx(
        transcribe_segments=[],
        aligned_segments=[],
        calls=calls,
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "whisperx", fake_whisperx)

    progress_updates: list[float] = []
    provider = LocalASRProvider(enable_vocal_separation=False)
    segments = provider.transcribe(audio_path, language="it", on_progress=progress_updates.append)

    assert segments == []
    assert "load_align_model" not in calls
    assert "align" not in calls
    assert torch_counters["empty_cache"] == 1
    assert progress_updates[-1] == 1.0


def test_local_provider_reports_missing_demucs_without_spawning_subprocess(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证开启人声分离且未安装 demucs 时直接报错并提示 sync:gpu，不启动子进程。"""
    from app.asr import local as local_module
    from app.asr.local import LocalASRError, LocalASRProvider

    audio_path = tmp_path / "movie.wav"
    audio_path.write_bytes(b"fake-wav")

    original_find_spec = importlib.util.find_spec
    monkeypatch.setattr(
        local_module.importlib.util,
        "find_spec",
        lambda name: None if name == "demucs" else original_find_spec(name),
    )

    spawned = False

    def fail_popen(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal spawned
        spawned = True
        raise AssertionError("不应启动 demucs 子进程")

    monkeypatch.setattr(local_module.subprocess, "Popen", fail_popen)

    provider = LocalASRProvider(enable_vocal_separation=True)
    with pytest.raises(LocalASRError, match=r"demucs.*sync:gpu|sync:gpu.*demucs"):
        provider.transcribe(audio_path, language="it", work_dir=tmp_path / "work")

    assert spawned is False


def test_local_provider_separates_vocals_with_demucs_then_runs_whisperx(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证开启人声分离时先以 Demucs 分离人声至 work_dir/demucs，再将 vocals.wav 交给 WhisperX。"""
    from app.asr import local as local_module
    from app.asr.local import LocalASRProvider

    audio_path = tmp_path / "movie.wav"
    audio_path.write_bytes(b"fake-wav")
    work_dir = tmp_path / "work"

    monkeypatch.setattr(
        local_module.importlib.util,
        "find_spec",
        lambda name: object() if name == "demucs" else None,
    )

    recorded_cmds: list[list[str]] = []

    class _FakeProcess:
        def __init__(self, cmd: list[str], **_kwargs: Any) -> None:
            recorded_cmds.append(list(cmd))
            out_dir = Path(cmd[cmd.index("-o") + 1])
            vocals_path = out_dir / "htdemucs" / audio_path.stem / "vocals.wav"
            vocals_path.parent.mkdir(parents=True, exist_ok=True)
            vocals_path.write_bytes(b"vocals-only-wav")
            self.returncode = 0

        def __enter__(self) -> "_FakeProcess":
            return self

        def __exit__(self, *_exc: Any) -> None:
            return None

        def communicate(self) -> tuple[str, str]:
            return "", ""

        def poll(self) -> int:
            return self.returncode

    monkeypatch.setattr(local_module.subprocess, "Popen", _FakeProcess)

    fake_torch, _ = _make_fake_torch(cuda_available=True)
    calls: dict[str, Any] = {}
    fake_whisperx = _make_fake_whisperx(
        transcribe_segments=[{"start": 0.0, "end": 2.0, "text": "Ciao!"}],
        aligned_segments=[
            {
                "start": 0.0,
                "end": 2.0,
                "text": "Ciao!",
                "words": [{"word": "Ciao!", "start": 0.1, "end": 1.9}],
            }
        ],
        calls=calls,
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "whisperx", fake_whisperx)

    stage_updates: list[str] = []
    progress_updates: list[float] = []
    provider = LocalASRProvider(
        model="large-v3",
        device="cuda",
        compute_type="float16",
        enable_vocal_separation=True,
    )
    segments = provider.transcribe(
        audio_path,
        language="it",
        work_dir=work_dir,
        on_progress=progress_updates.append,
        on_stage=stage_updates.append,
    )

    expected_demucs_dir = work_dir / "demucs"
    expected_vocals = expected_demucs_dir / "htdemucs" / "movie" / "vocals.wav"
    assert recorded_cmds == [
        [
            sys.executable,
            "-m",
            "demucs",
            "--two-stems",
            "vocals",
            "-n",
            "htdemucs",
            "-d",
            "cuda",
            "-o",
            str(expected_demucs_dir),
            str(audio_path),
        ]
    ]
    assert calls["load_audio"] == str(expected_vocals)
    assert len(segments) == 1
    assert any("人声分离" in msg or "分离人声" in msg for msg in stage_updates)
    assert progress_updates == sorted(progress_updates)
    assert progress_updates[-1] == 1.0


@pytest.mark.parametrize(
    ("returncode", "create_vocals", "match_pattern"),
    [
        (2, False, "Demucs 人声分离失败"),
        (0, False, "未生成有效人声轨"),
    ],
)
def test_local_provider_raises_when_demucs_fails_or_missing_vocals(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    returncode: int,
    create_vocals: bool,
    match_pattern: str,
) -> None:
    """验证 Demucs 非零退出或未生成有效 vocals.wav 时抛出 LocalASRError。"""
    from app.asr import local as local_module
    from app.asr.local import LocalASRError, LocalASRProvider

    audio_path = tmp_path / "movie.wav"
    audio_path.write_bytes(b"fake-wav")

    monkeypatch.setattr(
        local_module.importlib.util,
        "find_spec",
        lambda name: object() if name == "demucs" else None,
    )

    class _FakeProcess:
        def __init__(self, _cmd: list[str], **_kwargs: Any) -> None:
            self.returncode = returncode

        def __enter__(self) -> "_FakeProcess":
            return self

        def __exit__(self, *_exc: Any) -> None:
            return None

        def communicate(self) -> tuple[str, str]:
            return "", "boom" if returncode != 0 else ""

        def poll(self) -> int:
            return self.returncode

    monkeypatch.setattr(local_module.subprocess, "Popen", _FakeProcess)

    provider = LocalASRProvider(enable_vocal_separation=True)
    with pytest.raises(LocalASRError, match=match_pattern):
        provider.transcribe(audio_path, language="it", work_dir=tmp_path / "work")


def test_local_provider_cancels_running_demucs_subprocess(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 Demucs 子进程运行期间触发取消令牌时能中止进程并抛出 TaskCancelledError。"""
    from app.asr import local as local_module
    from app.asr.local import LocalASRProvider

    audio_path = tmp_path / "movie.wav"
    audio_path.write_bytes(b"fake-wav")

    monkeypatch.setattr(
        local_module.importlib.util,
        "find_spec",
        lambda name: object() if name == "demucs" else None,
    )

    real_popen = subprocess.Popen
    started = threading.Event()

    def fake_popen(_cmd: list[str], **kwargs: Any) -> subprocess.Popen[str]:
        started.set()
        return real_popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            **kwargs,
        )

    monkeypatch.setattr(local_module.subprocess, "Popen", fake_popen)

    token = TaskCancellationToken("task-demucs-cancel")

    def cancel_soon() -> None:
        started.wait(timeout=2.0)
        time.sleep(0.1)
        token.cancel()

    canceller = threading.Thread(target=cancel_soon, daemon=True)
    canceller.start()

    provider = LocalASRProvider(enable_vocal_separation=True)
    with pytest.raises(TaskCancelledError):
        provider.transcribe(
            audio_path,
            language="it",
            work_dir=tmp_path / "work",
            cancel_token=token,
        )
    canceller.join(timeout=2.0)


def test_local_provider_cancels_after_whisperx_transcribe_before_alignment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证转录完成后触发取消令牌时跳过词级对齐并抛出 TaskCancelledError。"""
    from app.asr.local import LocalASRProvider

    audio_path = tmp_path / "movie.wav"
    audio_path.write_bytes(b"fake-wav")

    token = TaskCancellationToken("task-align-cancel")
    fake_torch, torch_counters = _make_fake_torch(cuda_available=True)
    calls: dict[str, Any] = {}
    fake_whisperx = _make_fake_whisperx(
        transcribe_segments=[{"start": 0.0, "end": 2.0, "text": "Ciao."}],
        aligned_segments=[],
        calls=calls,
        on_after_transcribe=token.cancel,
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "whisperx", fake_whisperx)

    provider = LocalASRProvider(enable_vocal_separation=False)
    with pytest.raises(TaskCancelledError):
        provider.transcribe(audio_path, language="it", cancel_token=token)

    assert "load_align_model" not in calls
    assert "align" not in calls
    assert torch_counters["empty_cache"] == 1
