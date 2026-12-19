import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from app.asr import cloud as cloud_module
from app.asr.base import ASRProvider
from app.asr.cloud import CloudASRProvider
from app.asr.mock import MockASRProvider
from app.cli import main as cli_main
from app.cli.sink import SIGINT_EXIT_CODE
from app.cli.state import load_task_state, resolve_task_paths
from app.pipeline import audio as audio_module
from app.pipeline.audio import MediaFileNotFoundError, MediaProbeError
from app.schemas import SubtitleSegment

runner = CliRunner()
WIDE_ENV = {"COLUMNS": "360"}


def _fake_multitrack_ffprobe(_source_path: Path) -> dict[str, Any]:
    """返回包含英/意双音轨的假 ffprobe 元数据，意大利语轨索引为 2。"""
    return {
        "streams": [
            {
                "index": 1,
                "codec_name": "aac",
                "channels": 2,
                "disposition": {"default": 1},
                "tags": {"language": "eng", "title": "English Dub"},
            },
            {
                "index": 2,
                "codec_name": "dts",
                "channels": 6,
                "disposition": {"default": 0},
                "tags": {"language": "ita", "title": "Italian Original"},
            },
        ]
    }


def _create_dummy_video(tmp_path: Path, name: str = "la-grande-bellezza.mkv") -> Path:
    """在临时目录中创建一个占位视频文件。"""
    video_path = tmp_path / name
    video_path.write_bytes(b"fake-video-content")
    return video_path


@pytest.fixture
def isolated_cli_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """将 CLI 本地状态目录隔离到测试临时目录，避免污染真实 data 目录。"""
    base_dir = tmp_path / "cli-tasks"
    monkeypatch.setattr(cli_main, "get_tasks_base_dir", lambda: base_dir)
    return base_dir


def test_probe_displays_audio_tracks_and_highlights_recommended_italian_track(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 subflow probe 表格输出全部 Audio Track 并高亮推荐的意大利语轨。"""
    video = _create_dummy_video(tmp_path)
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    result = runner.invoke(cli_main.app, ["probe", str(video)], env=WIDE_ENV)

    assert result.exit_code == 0
    assert "English Dub" in result.output
    assert "Italian Original" in result.output
    assert "★ 推荐" in result.output
    assert "推荐音轨索引：2" in result.output


def test_probe_handles_empty_audio_tracks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证无音轨容器给出提示并正常退出。"""
    video = _create_dummy_video(tmp_path, "silent.mp4")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: lambda _p: {"streams": []})

    result = runner.invoke(cli_main.app, ["probe", str(video)], env=WIDE_ENV)

    assert result.exit_code == 0
    assert "未在文件中检测到任何音轨" in result.output


@pytest.mark.parametrize(
    "error",
    [
        MediaFileNotFoundError("电影文件不存在或不是有效文件"),
        MediaProbeError("ffprobe 探测失败: invalid data"),
    ],
)
def test_probe_exits_nonzero_on_probe_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    """验证文件不存在或 ffprobe 探测异常时返回非零退出码并输出错误提示。"""

    def failing_ffprobe(_source_path: Path) -> dict[str, Any]:
        raise error

    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: failing_ffprobe)

    result = runner.invoke(cli_main.app, ["probe", str(tmp_path / "missing.mkv")], env=WIDE_ENV)

    assert result.exit_code == 1
    assert "探测失败" in result.output
    assert str(error) in result.output


def test_run_mock_completes_and_persists_transcript_state_json(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 subflow run --provider mock 打通进度展示与 Transcript 本地 JSON 落盘闭环。"""
    video = _create_dummy_video(tmp_path, "roma.mkv")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    result = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "mock"],
        env=WIDE_ENV,
    )

    assert result.exit_code == 0
    assert "已自动跳过人声分离" in result.output
    assert "任务完成" in result.output

    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    state = load_task_state(paths.state_path)
    assert state is not None
    assert state.status == "completed"
    assert state.progress == 100
    assert state.title == "roma"
    assert state.source_path == str(video.resolve())
    assert state.output_path == str(video.resolve().with_name("roma.zh.srt"))
    assert state.audio_track is not None
    assert state.audio_track.index == 2
    assert len(state.segments) == 2
    assert state.segments[0].source_text == "Buonasera a tutti, benvenuti a Roma."


def test_run_supports_explicit_track_custom_output_and_no_vocal_separation(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 --track、-o/--output 与 --no-vocal-separation 参数覆盖生效。"""
    video = _create_dummy_video(tmp_path, "roma.mkv")
    custom_output = tmp_path / "exports" / "custom.srt"
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    result = runner.invoke(
        cli_main.app,
        [
            "run",
            str(video),
            "--provider",
            "mock",
            "--track",
            "1",
            "--no-vocal-separation",
            "-o",
            str(custom_output),
        ],
        env=WIDE_ENV,
    )

    assert result.exit_code == 0
    assert "已自动跳过人声分离" not in result.output

    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    state = load_task_state(paths.state_path)
    assert state is not None
    assert state.audio_track is not None
    assert state.audio_track.index == 1
    assert state.output_path == str(custom_output.resolve())


def test_run_rejects_unknown_track_index(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证显式传入不存在的 --track 索引时报错退出且不落盘。"""
    video = _create_dummy_video(tmp_path, "roma.mkv")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    result = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "mock", "--track", "99"],
        env=WIDE_ENV,
    )

    assert result.exit_code == 1
    assert "未在影片中找到索引为 99 的音轨" in result.output
    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    assert not paths.state_path.exists()


def test_run_fails_fast_when_output_srt_exists_and_allows_force_overwrite(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证目标 .srt 已存在且未传 --force 时前置拦截，传 --force 后放行执行。"""
    video = _create_dummy_video(tmp_path, "roma.mkv")
    existing_srt = video.with_name("roma.zh.srt")
    existing_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n已有字幕\n", encoding="utf-8")

    probe_called = False

    def spy_ffprobe(source_path: Path) -> dict[str, Any]:
        nonlocal probe_called
        probe_called = True
        return _fake_multitrack_ffprobe(source_path)

    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: spy_ffprobe)

    # 未传 --force 时必须在探测与识别启动前直接退出
    blocked = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "mock"],
        env=WIDE_ENV,
    )
    assert blocked.exit_code == 1
    assert "目标字幕已存在" in blocked.output
    assert not probe_called

    # 显式传入 --force 后允许继续执行并完成落盘
    allowed = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "mock", "--force"],
        env=WIDE_ENV,
    )
    assert allowed.exit_code == 0
    assert probe_called
    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    assert load_task_state(paths.state_path) is not None


def test_run_fails_fast_when_transcript_exists_and_allows_force_overwrite(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证同一影片已存在本地 Transcript 时重复 run 被拦截，传 --force 后允许覆盖重跑。"""
    video = _create_dummy_video(tmp_path, "roma.mkv")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    # 首次执行生成本地 Transcript
    first = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "mock"],
        env=WIDE_ENV,
    )
    assert first.exit_code == 0

    # 二次执行不带 --force 时在调用 ASR 前快速失败并提示改用 resume / retranslate
    asr_called = False

    class SpyASRProvider(MockASRProvider):
        def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
            nonlocal asr_called
            asr_called = True
            return super().transcribe(audio_path, language=language)

    monkeypatch.setattr(cli_main, "get_asr_provider", lambda _name=None: SpyASRProvider())

    duplicate = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "mock"],
        env=WIDE_ENV,
    )
    assert duplicate.exit_code == 1
    assert "本地已存在该影片的 Transcript 状态" in duplicate.output
    assert "resume" in duplicate.output
    assert "retranslate" in duplicate.output
    assert not asr_called

    # 显式传入 --force 时允许覆盖重跑
    forced = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "mock", "--force"],
        env=WIDE_ENV,
    )
    assert forced.exit_code == 0
    assert asr_called


def test_run_exits_with_130_on_sigint_cancellation(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证运行中收到 SIGINT 时安全取消流水线、落盘 cancelled 并返回退出码 130。"""
    original_handler = signal.getsignal(signal.SIGINT)
    video = _create_dummy_video(tmp_path, "roma.mkv")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    class InterruptingASRProvider(ASRProvider):
        def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
            os.kill(os.getpid(), signal.SIGINT)
            # 留出极短窗口让信号回调启动的守护线程置位取消令牌
            time.sleep(0.05)
            return [
                SubtitleSegment(
                    seq=1,
                    start_ms=0,
                    end_ms=1000,
                    source_text="Ciao.",
                )
            ]

    monkeypatch.setattr(cli_main, "get_asr_provider", lambda _name=None: InterruptingASRProvider())

    result = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "mock"],
        env=WIDE_ENV,
    )

    assert result.exit_code == SIGINT_EXIT_CODE
    assert signal.getsignal(signal.SIGINT) is original_handler
    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    state = load_task_state(paths.state_path)
    assert state is not None
    assert state.status == "cancelled"
    assert state.segments == []


def test_run_exits_with_1_when_asr_fails(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 ASR 阶段抛出异常时返回退出码 1 并落盘 failed 状态与错误信息。"""
    video = _create_dummy_video(tmp_path, "roma.mkv")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    class FailingASRProvider(ASRProvider):
        def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
            raise RuntimeError("asr backend down")

    monkeypatch.setattr(cli_main, "get_asr_provider", lambda _name=None: FailingASRProvider())

    result = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "mock"],
        env=WIDE_ENV,
    )

    assert result.exit_code == 1
    assert "asr backend down" in result.output
    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    state = load_task_state(paths.state_path)
    assert state is not None
    assert state.status == "failed"
    assert state.error_message == "asr backend down"


def test_list_shows_empty_message_when_no_tasks_exist(
    isolated_cli_dir: Path,
) -> None:
    """验证无本地任务状态时 subflow list 输出友好提示并正常退出。"""
    result = runner.invoke(cli_main.app, ["list"], env=WIDE_ENV)

    assert result.exit_code == 0
    assert "本地暂无已保存的任务状态" in result.output


def test_list_displays_saved_tasks_summary_and_state_path(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 subflow list 表格列出本地已保存任务的片名、源路径、阶段进度与状态文件路径。"""
    video = _create_dummy_video(tmp_path, "cinema-paradiso.mkv")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    run_result = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "mock"],
        env=WIDE_ENV,
    )
    assert run_result.exit_code == 0

    list_result = runner.invoke(cli_main.app, ["list"], env=WIDE_ENV)

    assert list_result.exit_code == 0
    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    assert "cinema-paradiso" in list_result.output
    assert str(video.resolve()) in list_result.output
    assert "已完成 (100%)" in list_result.output
    assert "0/2" in list_result.output
    assert str(paths.state_path) in list_result.output


def test_run_cloud_extracts_chunks_splits_long_segments_and_cleans_tmp(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 cloud 端到端链路：跳过人声分离、提取音轨、切片偏移还原、长句切分与落盘清理。"""
    video = _create_dummy_video(tmp_path, "nuovo-cinema.mkv")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    extracted_calls: list[tuple[Path, Path, int | None]] = []

    def fake_extractor(
        source_path: Path,
        output_path: Path,
        track_index: int | None = None,
        cancel_token: Any = None,
        on_progress: Any = None,
    ) -> Path:
        extracted_calls.append((source_path, output_path, track_index))
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # 写入超过 max_upload_bytes（1024）的音频触发 cloud 切片链路
        output_path.write_bytes(b"W" * 2048)
        if on_progress is not None:
            on_progress(1.0)
        return output_path

    monkeypatch.setattr(cli_main, "get_audio_extractor", lambda: fake_extractor)
    monkeypatch.setattr(cloud_module, "probe_media_duration_ms", lambda _p: 30 * 60 * 1000)

    def fake_cloud_ffmpeg(cmd: list[str], cancel_token: Any = None) -> tuple[int, str]:
        if "silencedetect=noise=-35dB:d=0.5" in cmd:
            return (
                0,
                "[silencedetect @ 0x1] silence_end: 900.5 | silence_duration: 1.0\n",
            )
        Path(cmd[-1]).write_bytes(b"mp3-chunk")
        return 0, ""

    monkeypatch.setattr(cloud_module, "_run_cancellable_ffmpeg", fake_cloud_ffmpeg)

    responses = [
        # 第一片包含一条 9.5 秒超长句与词级时间戳，验证落盘前会被统一长句切分
        SimpleNamespace(
            segments=[
                SimpleNamespace(
                    start=0.0,
                    end=9.5,
                    text="Buonasera amici miei. Oggi parliamo di Roma.",
                )
            ],
            words=[
                SimpleNamespace(start=0.0, end=1.0, word="Buonasera"),
                SimpleNamespace(start=1.1, end=2.2, word="amici"),
                SimpleNamespace(start=2.3, end=3.8, word="miei."),
                SimpleNamespace(start=4.2, end=5.5, word="Oggi"),
                SimpleNamespace(start=5.6, end=7.0, word="parliamo"),
                SimpleNamespace(start=7.1, end=8.5, word="di"),
                SimpleNamespace(start=8.6, end=9.5, word="Roma."),
            ],
        ),
        # 第二片位于 900_000ms 偏移之后，验证全局时间戳偏移还原
        SimpleNamespace(
            segments=[SimpleNamespace(start=2.0, end=4.5, text="Arrivederci.")],
            words=[],
        ),
    ]

    class _FakeTranscriptions:
        def create(self, **_kwargs: Any) -> Any:
            return responses.pop(0)

    fake_client = SimpleNamespace(audio=SimpleNamespace(transcriptions=_FakeTranscriptions()))
    provider = CloudASRProvider(
        model="whisper-large-v3",
        client=fake_client,
        max_upload_bytes=1024,
    )
    monkeypatch.setattr(cli_main, "get_asr_provider", lambda _name=None: provider)

    result = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "cloud"],
        env=WIDE_ENV,
    )

    assert result.exit_code == 0
    assert "当前为 cloud 模式, 已自动跳过人声分离" in result.output

    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    assert extracted_calls == [(video.resolve(), paths.tmp_dir / "audio.wav", 2)]
    # Transcript 落盘成功后应自动清理任务临时目录
    assert not paths.tmp_dir.exists()

    state = load_task_state(paths.state_path)
    assert state is not None
    assert state.status == "completed"
    assert [(seg.seq, seg.start_ms, seg.end_ms, seg.source_text) for seg in state.segments] == [
        (1, 0, 3_800, "Buonasera amici miei."),
        (2, 4_200, 9_500, "Oggi parliamo di Roma."),
        (3, 902_000, 904_500, "Arrivederci."),
    ]
    # 确保词级临时字段不会序列化污染 state.json
    assert '"words"' not in paths.state_path.read_text(encoding="utf-8")


def test_run_retains_tmp_audio_on_failure_and_cleans_stale_files_on_force_rerun(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证识别失败时保留临时音频供排错，且下次 --force 重跑时覆盖清理旧临时文件。"""
    video = _create_dummy_video(tmp_path, "malena.mkv")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    def fake_extractor(
        source_path: Path,
        output_path: Path,
        track_index: int | None = None,
        cancel_token: Any = None,
        on_progress: Any = None,
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"extracted-wav")
        return output_path

    monkeypatch.setattr(cli_main, "get_audio_extractor", lambda: fake_extractor)

    class FailingCloudLikeProvider(ASRProvider):
        requires_audio_extraction = True

        def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
            raise RuntimeError("cloud rate limit")

    monkeypatch.setattr(
        cli_main,
        "get_asr_provider",
        lambda _name=None: FailingCloudLikeProvider(),
    )

    failed = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "cloud"],
        env=WIDE_ENV,
    )
    assert failed.exit_code == 1

    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    # 失败时应保留临时目录及已提取音轨供排查
    assert (paths.tmp_dir / "audio.wav").is_file()
    stale_marker = paths.tmp_dir / "stale-debug.bin"
    stale_marker.write_bytes(b"stale")

    seen_stale_during_rerun: list[bool] = []

    class SucceedingCloudLikeProvider(ASRProvider):
        requires_audio_extraction = True

        def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
            seen_stale_during_rerun.append(stale_marker.exists())
            return [
                SubtitleSegment(seq=1, start_ms=0, end_ms=2000, source_text="Ciao Sicilia."),
            ]

    monkeypatch.setattr(
        cli_main,
        "get_asr_provider",
        lambda _name=None: SucceedingCloudLikeProvider(),
    )

    rerun = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "cloud", "--force"],
        env=WIDE_ENV,
    )
    assert rerun.exit_code == 0
    assert seen_stale_during_rerun == [False]
    assert not paths.tmp_dir.exists()


def test_run_extraction_sigint_cancels_subprocess_and_retains_tmp_dir(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证提取阶段收到 SIGINT 时中止 ffmpeg 子进程、返回 130 并保留临时目录。"""
    video = _create_dummy_video(tmp_path, "ladri-di-biciclette.mkv")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)
    monkeypatch.setattr(audio_module, "probe_media_duration_ms", lambda _p: 10_000)

    real_popen = subprocess.Popen
    spawned: list[subprocess.Popen[Any]] = []

    def fake_popen(cmd: list[str], **kwargs: Any) -> subprocess.Popen[Any]:
        # 先写入部分临时产物，随后阻塞等待 SIGINT 取消
        Path(cmd[-1]).write_bytes(b"partial-audio")
        proc = real_popen([sys.executable, "-c", "import time; time.sleep(30)"], **kwargs)
        spawned.append(proc)
        threading.Timer(0.1, lambda: os.kill(os.getpid(), signal.SIGINT)).start()
        return proc

    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    class CloudStubProvider(ASRProvider):
        requires_audio_extraction = True

        def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
            raise AssertionError("提取被取消后不应进入识别阶段")

    monkeypatch.setattr(cli_main, "get_asr_provider", lambda _name=None: CloudStubProvider())

    result = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "cloud"],
        env=WIDE_ENV,
    )

    assert result.exit_code == SIGINT_EXIT_CODE
    assert len(spawned) == 1
    assert spawned[0].poll() is not None

    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    state = load_task_state(paths.state_path)
    assert state is not None
    assert state.status == "cancelled"
    assert (paths.tmp_dir / "audio.wav").is_file()
