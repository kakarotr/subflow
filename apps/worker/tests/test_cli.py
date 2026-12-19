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
from app.cli.state import load_task_state, resolve_task_paths, save_task_state
from app.pipeline import audio as audio_module
from app.pipeline.audio import MediaFileNotFoundError, MediaProbeError
from app.schemas import CliTaskState, MovieContext, MovieGlossaryEntry, SubtitleSegment

runner = CliRunner()
WIDE_ENV = {"COLUMNS": "360"}


class StubSubtitleTranslator:
    """返回确定性纯中文译文的默认测试翻译器替身。"""

    def translate_batch(
        self,
        batch: list[SubtitleSegment],
        *,
        movie_context: MovieContext | None = None,
        previous_translations: list[SubtitleSegment] | None = None,
    ) -> dict[int, str]:
        return {seg.seq: f"中文译文第{seg.seq}句。" for seg in batch}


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
    """将 CLI 本地状态目录隔离到测试临时目录，并注入默认翻译器替身避免真实网络请求。"""
    base_dir = tmp_path / "cli-tasks"
    monkeypatch.setattr(cli_main, "get_tasks_base_dir", lambda: base_dir)
    monkeypatch.setattr(cli_main, "get_translator", lambda: StubSubtitleTranslator())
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
    assert "2/2" in list_result.output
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


def test_run_parses_json_and_text_context_and_title_override(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 --context（.json/.txt/.md）解析、--title 覆盖以及无上下文默认运行。"""
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)
    seen_contexts: list[MovieContext | None] = []

    class RecordingTranslator(StubSubtitleTranslator):
        def translate_batch(
            self,
            batch: list[SubtitleSegment],
            *,
            movie_context: MovieContext | None = None,
            previous_translations: list[SubtitleSegment] | None = None,
        ) -> dict[int, str]:
            seen_contexts.append(movie_context)
            return super().translate_batch(
                batch,
                movie_context=movie_context,
                previous_translations=previous_translations,
            )

    monkeypatch.setattr(cli_main, "get_translator", lambda: RecordingTranslator())

    # 1. 结构化 .json + --title 覆盖片名
    video_json = _create_dummy_video(tmp_path, "json-film.mkv")
    ctx_json = tmp_path / "movie.json"
    ctx_json.write_text(
        '{"title": "旧片名", "synopsis": "罗马电影故事", '
        '"glossary": [{"source": "Roma", "target": "罗马"}]}',
        encoding="utf-8",
    )
    res_json = runner.invoke(
        cli_main.app,
        [
            "run",
            str(video_json),
            "--provider",
            "mock",
            "--context",
            str(ctx_json),
            "--title",
            "新片名",
        ],
        env=WIDE_ENV,
    )
    assert res_json.exit_code == 0
    state_json = load_task_state(
        resolve_task_paths(video_json, base_dir=isolated_cli_dir).state_path
    )
    assert state_json is not None
    assert state_json.title == "新片名"
    assert state_json.movie_context is not None
    assert state_json.movie_context.title == "新片名"
    assert state_json.movie_context.synopsis == "罗马电影故事"
    assert state_json.movie_context.glossary is not None
    assert state_json.movie_context.glossary[0].target == "罗马"
    assert video_json.with_name("json-film.zh.srt").is_file()

    # 2. 纯文本 .md 作为 synopsis
    video_md = _create_dummy_video(tmp_path, "md-film.mkv")
    ctx_md = tmp_path / "notes.md"
    ctx_md.write_text("战后意大利家庭温情故事。", encoding="utf-8")
    res_md = runner.invoke(
        cli_main.app,
        ["run", str(video_md), "--provider", "mock", "--context", str(ctx_md)],
        env=WIDE_ENV,
    )
    assert res_md.exit_code == 0
    state_md = load_task_state(resolve_task_paths(video_md, base_dir=isolated_cli_dir).state_path)
    assert state_md is not None
    assert state_md.movie_context == MovieContext(synopsis="战后意大利家庭温情故事。")

    # 3. 非法 .json 上下文在探测/ASR/翻译前快速失败
    video_bad = _create_dummy_video(tmp_path, "bad-film.mkv")
    bad_ctx = tmp_path / "bad.json"
    bad_ctx.write_text("{broken", encoding="utf-8")
    probe_called = False

    def spy_probe(source_path: Path) -> dict[str, Any]:
        nonlocal probe_called
        probe_called = True
        return _fake_multitrack_ffprobe(source_path)

    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: spy_probe)
    res_bad = runner.invoke(
        cli_main.app,
        ["run", str(video_bad), "--provider", "mock", "--context", str(bad_ctx)],
        env=WIDE_ENV,
    )
    assert res_bad.exit_code == 1
    assert "上下文" in res_bad.output
    assert not probe_called
    assert len(seen_contexts) == 2


def test_run_translates_in_batches_exports_wrapped_chinese_srt_and_respects_sliding_window(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 45 条分句按批翻译、携带前 5 条滑动上下文并导出断行纯中文 UTF-8 .srt。"""
    video = _create_dummy_video(tmp_path, "la-dolce-vita.mkv")
    custom_out = tmp_path / "subtitles" / "custom.zh.srt"
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    class ManySegmentsASR(ASRProvider):
        def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
            return [
                SubtitleSegment(
                    seq=i,
                    start_ms=(i - 1) * 1000,
                    end_ms=i * 1000,
                    source_text=f"Dialogo italiano numero {i}.",
                )
                for i in range(1, 46)
            ]

    seen_prev_seqs: list[list[int]] = []

    class WindowRecordingTranslator:
        def translate_batch(
            self,
            batch: list[SubtitleSegment],
            *,
            movie_context: MovieContext | None = None,
            previous_translations: list[SubtitleSegment] | None = None,
        ) -> dict[int, str]:
            seen_prev_seqs.append([seg.seq for seg in (previous_translations or [])])
            return {
                seg.seq: (
                    "我们今天晚上必须出发去罗马车站，不然就会错过最后一班。"
                    if seg.seq == 1
                    else f"第{seg.seq}句中文。"
                )
                for seg in batch
            }

    monkeypatch.setattr(cli_main, "get_asr_provider", lambda _name=None: ManySegmentsASR())
    monkeypatch.setattr(cli_main, "get_translator", lambda: WindowRecordingTranslator())

    result = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "mock", "-o", str(custom_out)],
        env=WIDE_ENV,
    )

    assert result.exit_code == 0
    assert seen_prev_seqs == [[], [36, 37, 38, 39, 40]]
    assert custom_out.is_file()
    srt_text = custom_out.read_text(encoding="utf-8")
    assert "Dialogo italiano" not in srt_text
    assert "我们今天晚上必须出发去罗马车站，\n不然就会错过最后一班。" in srt_text
    assert "45\n00:00:44,000 --> 00:00:45,000\n第45句中文。" in srt_text

    state = load_task_state(resolve_task_paths(video, base_dir=isolated_cli_dir).state_path)
    assert state is not None
    assert state.status == "completed"
    # state.json 保存未人为断行的自然中文译文
    assert (
        state.segments[0].translated_text
        == "我们今天晚上必须出发去罗马车站，不然就会错过最后一班。"
    )
    assert all(seg.translated_text for seg in state.segments)


def test_run_preserves_translated_batches_on_retry_exhaustion_and_sigint(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证重试耗尽或批次边界 SIGINT 时保留已落盘译文批次且不写出残缺 .srt。"""
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    class TwoBatchASR(ASRProvider):
        def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
            return [
                SubtitleSegment(
                    seq=i,
                    start_ms=(i - 1) * 1000,
                    end_ms=i * 1000,
                    source_text=f"Linea {i}.",
                )
                for i in range(1, 43)
            ]

    monkeypatch.setattr(cli_main, "get_asr_provider", lambda _name=None: TwoBatchASR())

    # 1. 第 2 批连续失败（3 次重试耗尽）
    video_fail = _create_dummy_video(tmp_path, "fail-batch.mkv")

    class SecondBatchFailingTranslator:
        def __init__(self) -> None:
            self.calls = 0

        def translate_batch(
            self,
            batch: list[SubtitleSegment],
            *,
            movie_context: MovieContext | None = None,
            previous_translations: list[SubtitleSegment] | None = None,
        ) -> dict[int, str]:
            self.calls += 1
            if self.calls == 1:
                return {seg.seq: f"已译{seg.seq}" for seg in batch}
            raise RuntimeError("llm quota exceeded")

    failing_translator = SecondBatchFailingTranslator()
    monkeypatch.setattr(cli_main, "get_translator", lambda: failing_translator)

    res_fail = runner.invoke(
        cli_main.app,
        ["run", str(video_fail), "--provider", "mock"],
        env=WIDE_ENV,
    )
    assert res_fail.exit_code == 1
    assert failing_translator.calls == 5
    assert not video_fail.with_name("fail-batch.zh.srt").exists()
    state_fail = load_task_state(
        resolve_task_paths(video_fail, base_dir=isolated_cli_dir).state_path
    )
    assert state_fail is not None
    assert state_fail.status == "failed"
    assert sum(1 for seg in state_fail.segments if seg.translated_text) == 40
    assert state_fail.segments[40].translated_text is None

    # 2. 第 2 批前收到 SIGINT 中断
    video_cancel = _create_dummy_video(tmp_path, "cancel-batch.mkv")

    class InterruptingTranslator:
        def __init__(self) -> None:
            self.calls = 0

        def translate_batch(
            self,
            batch: list[SubtitleSegment],
            *,
            movie_context: MovieContext | None = None,
            previous_translations: list[SubtitleSegment] | None = None,
        ) -> dict[int, str]:
            self.calls += 1
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(0.05)
            return {seg.seq: f"中断前{seg.seq}" for seg in batch}

    interrupting_translator = InterruptingTranslator()
    monkeypatch.setattr(cli_main, "get_translator", lambda: interrupting_translator)

    res_cancel = runner.invoke(
        cli_main.app,
        ["run", str(video_cancel), "--provider", "mock"],
        env=WIDE_ENV,
    )
    assert res_cancel.exit_code == SIGINT_EXIT_CODE
    assert interrupting_translator.calls == 1
    assert not video_cancel.with_name("cancel-batch.zh.srt").exists()
    state_cancel = load_task_state(
        resolve_task_paths(video_cancel, base_dir=isolated_cli_dir).state_path
    )
    assert state_cancel is not None
    assert state_cancel.status == "cancelled"
    assert sum(1 for seg in state_cancel.segments if seg.translated_text) == 40
    assert state_cancel.segments[40].translated_text is None


def test_run_existing_srt_skips_asr_and_llm_until_forced(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证目标 .srt 已存在且未传 --force 时不调用 ASR 与 LLM，传 --force 后覆盖写出新字幕。"""
    video = _create_dummy_video(tmp_path, "overwrite-check.mkv")
    srt_path = video.with_name("overwrite-check.zh.srt")
    srt_path.write_text("1\n00:00:00,000 --> 00:00:01,000\n旧字幕\n", encoding="utf-8")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    asr_called = False
    llm_called = False

    class SpyASR(MockASRProvider):
        def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
            nonlocal asr_called
            asr_called = True
            return super().transcribe(audio_path, language=language)

    class SpyTranslator(StubSubtitleTranslator):
        def translate_batch(
            self,
            batch: list[SubtitleSegment],
            *,
            movie_context: MovieContext | None = None,
            previous_translations: list[SubtitleSegment] | None = None,
        ) -> dict[int, str]:
            nonlocal llm_called
            llm_called = True
            return super().translate_batch(
                batch,
                movie_context=movie_context,
                previous_translations=previous_translations,
            )

    monkeypatch.setattr(cli_main, "get_asr_provider", lambda _name=None: SpyASR())
    monkeypatch.setattr(cli_main, "get_translator", lambda: SpyTranslator())

    blocked = runner.invoke(cli_main.app, ["run", str(video), "--provider", "mock"], env=WIDE_ENV)
    assert blocked.exit_code == 1
    assert "目标字幕已存在" in blocked.output
    assert not asr_called
    assert not llm_called

    forced = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "mock", "--force"],
        env=WIDE_ENV,
    )
    assert forced.exit_code == 0
    assert asr_called
    assert llm_called
    assert "中文译文第1句。" in srt_path.read_text(encoding="utf-8")


@pytest.mark.parametrize("command", ["resume", "retranslate"])
def test_resume_and_retranslate_reject_missing_corrupt_or_empty_transcript_state(
    tmp_path: Path,
    isolated_cli_dir: Path,
    command: str,
) -> None:
    """验证 resume 与 retranslate 对不存在、损坏或缺少 Transcript 的状态均报错退出。"""
    # 1. 不存在的原视频与不存在的状态 JSON
    missing_video = tmp_path / "missing-movie.mkv"
    res_missing_video = runner.invoke(cli_main.app, [command, str(missing_video)], env=WIDE_ENV)
    assert res_missing_video.exit_code == 1
    assert "未找到" in res_missing_video.output

    missing_json = tmp_path / "missing-state.json"
    res_missing_json = runner.invoke(cli_main.app, [command, str(missing_json)], env=WIDE_ENV)
    assert res_missing_json.exit_code == 1
    assert "不存在" in res_missing_json.output

    # 2. 损坏的状态 JSON
    corrupt_json = tmp_path / "corrupt-state.json"
    corrupt_json.write_text("{not valid json", encoding="utf-8")
    res_corrupt = runner.invoke(cli_main.app, [command, str(corrupt_json)], env=WIDE_ENV)
    assert res_corrupt.exit_code == 1
    assert "无法解析" in res_corrupt.output

    # 3. 尚未产出 Transcript（segments 为空）的状态文件
    empty_state_path = tmp_path / "empty-transcript.json"
    save_task_state(
        empty_state_path,
        CliTaskState(
            task_id="empty-task",
            title="Empty Movie",
            source_path=str(tmp_path / "empty.mkv"),
            output_path=str(tmp_path / "empty.zh.srt"),
            segments=[],
        ),
    )
    res_empty = runner.invoke(cli_main.app, [command, str(empty_state_path)], env=WIDE_ENV)
    assert res_empty.exit_code == 1
    assert "Transcript" in res_empty.output


def _save_partial_state(
    video: Path,
    base_dir: Path,
    *,
    output_path: Path | None = None,
    translated_count: int = 6,
    total_count: int = 9,
    movie_context: MovieContext | None = None,
    title: str | None = None,
) -> Path:
    """在隔离目录中写入一个含已译/未译分句的本地任务状态 JSON。"""
    paths = resolve_task_paths(video, base_dir=base_dir)
    target_out = output_path or video.with_name(f"{video.stem}.zh.srt")
    segments = [
        SubtitleSegment(
            seq=i,
            start_ms=(i - 1) * 1000,
            end_ms=i * 1000,
            source_text=f"Battuta italiana {i}.",
            translated_text=f"旧中文{i}" if i <= translated_count else None,
        )
        for i in range(1, total_count + 1)
    ]
    save_task_state(
        paths.state_path,
        CliTaskState(
            task_id=paths.task_dir.name,
            title=title or video.stem,
            source_path=str(video.resolve()),
            output_path=str(target_out.resolve()),
            status="failed" if translated_count < total_count else "translating",
            movie_context=movie_context,
            segments=segments,
        ),
    )
    return paths.state_path


def test_resume_translates_only_remaining_segments_via_video_path_and_state_json(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 resume 支持原视频与状态 JSON 双定位（含原视频已删除），仅补翻剩余分句且不重跑 ASR。"""

    def forbid_media(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("resume 不应调用 ffprobe/ffmpeg/ASR")

    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: forbid_media)
    monkeypatch.setattr(cli_main, "get_audio_extractor", lambda: forbid_media)
    monkeypatch.setattr(cli_main, "get_asr_provider", forbid_media)

    seen_calls: list[tuple[list[int], list[int]]] = []

    class RecordingTranslator:
        def translate_batch(
            self,
            batch: list[SubtitleSegment],
            *,
            movie_context: MovieContext | None = None,
            previous_translations: list[SubtitleSegment] | None = None,
        ) -> dict[int, str]:
            seen_calls.append(
                (
                    [seg.seq for seg in batch],
                    [seg.seq for seg in (previous_translations or [])],
                )
            )
            return {seg.seq: f"补翻中文{seg.seq}" for seg in batch}

    monkeypatch.setattr(cli_main, "get_translator", lambda: RecordingTranslator())

    # 1. 通过原视频路径定位并补翻前 6 句已译、后 3 句未译的任务
    video_a = _create_dummy_video(tmp_path, "resume-by-video.mkv")
    state_a = _save_partial_state(video_a, isolated_cli_dir, translated_count=6, total_count=9)
    res_a = runner.invoke(cli_main.app, ["resume", str(video_a)], env=WIDE_ENV)

    assert res_a.exit_code == 0
    assert seen_calls == [([7, 8, 9], [2, 3, 4, 5, 6])]
    srt_a = video_a.with_name("resume-by-video.zh.srt")
    assert srt_a.is_file()
    srt_a_text = srt_a.read_text(encoding="utf-8")
    assert "Battuta italiana" not in srt_a_text
    assert "旧中文1" in srt_a_text
    assert "补翻中文9" in srt_a_text
    loaded_a = load_task_state(state_a)
    assert loaded_a is not None and loaded_a.status == "completed"

    # 2. 删除原视频文件后通过状态 JSON 路径定位仍可正常补翻导出
    seen_calls.clear()
    video_b = _create_dummy_video(tmp_path, "moved-movie.mkv")
    state_b = _save_partial_state(video_b, isolated_cli_dir, translated_count=2, total_count=4)
    video_b.unlink()
    assert not video_b.exists()

    res_b = runner.invoke(cli_main.app, ["resume", str(state_b)], env=WIDE_ENV)

    assert res_b.exit_code == 0
    assert seen_calls == [([3, 4], [1, 2])]
    srt_b = tmp_path / "moved-movie.zh.srt"
    assert srt_b.is_file()
    srt_b_text = srt_b.read_text(encoding="utf-8")
    assert "旧中文2" in srt_b_text
    assert "补翻中文4" in srt_b_text
    loaded_b = load_task_state(state_b)
    assert loaded_b is not None and loaded_b.status == "completed"


def test_resume_skips_llm_and_exports_srt_when_all_segments_translated(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证所有分句已有译文时，resume 跳过 LLM 初始化与调用并直接导出纯中文 .srt。"""
    video = _create_dummy_video(tmp_path, "all-done.mkv")
    state_path = _save_partial_state(video, isolated_cli_dir, translated_count=3, total_count=3)

    def forbid_translator() -> Any:
        raise AssertionError("全量已译时不应初始化或调用翻译器")

    monkeypatch.setattr(cli_main, "get_translator", forbid_translator)

    result = runner.invoke(cli_main.app, ["resume", str(state_path)], env=WIDE_ENV)

    assert result.exit_code == 0
    assert "跳过 LLM" in result.output
    srt_path = video.with_name("all-done.zh.srt")
    assert srt_path.is_file()
    srt_text = srt_path.read_text(encoding="utf-8")
    assert "旧中文1" in srt_text
    assert "旧中文3" in srt_text
    assert "Battuta italiana" not in srt_text
    loaded = load_task_state(state_path)
    assert loaded is not None and loaded.status == "completed"


def test_retranslate_updates_or_reuses_movie_context_and_tolerates_missing_video(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 retranslate 支持更新/合并/沿用 Movie Context 清空重译，且原视频缺失时仍可完成。"""

    def forbid_media(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("retranslate 不应调用 ffprobe/ffmpeg/ASR")

    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: forbid_media)
    monkeypatch.setattr(cli_main, "get_audio_extractor", lambda: forbid_media)
    monkeypatch.setattr(cli_main, "get_asr_provider", forbid_media)

    seen_contexts: list[MovieContext | None] = []
    seen_seqs: list[list[int]] = []

    class ContextRecordingTranslator:
        def translate_batch(
            self,
            batch: list[SubtitleSegment],
            *,
            movie_context: MovieContext | None = None,
            previous_translations: list[SubtitleSegment] | None = None,
        ) -> dict[int, str]:
            seen_contexts.append(movie_context)
            seen_seqs.append([seg.seq for seg in batch])
            tag = movie_context.title if movie_context and movie_context.title else "沿用"
            return {seg.seq: f"{tag}-新译{seg.seq}" for seg in batch}

    monkeypatch.setattr(cli_main, "get_translator", lambda: ContextRecordingTranslator())

    initial_context = MovieContext(
        title="旧片名",
        synopsis="旧简介",
        glossary=[MovieGlossaryEntry(source="Roma", target="罗马")],
    )
    video = _create_dummy_video(tmp_path, "retranslate-movie.mkv")
    state_path = _save_partial_state(
        video,
        isolated_cli_dir,
        translated_count=3,
        total_count=3,
        movie_context=initial_context,
        title="旧片名",
    )

    # 1. 不传 --context / --title：沿用已有 Movie Context 全量清空覆盖重译
    res_reuse = runner.invoke(cli_main.app, ["retranslate", str(video)], env=WIDE_ENV)
    assert res_reuse.exit_code == 0
    assert seen_seqs == [[1, 2, 3]]
    assert seen_contexts == [initial_context]
    srt_path = video.with_name("retranslate-movie.zh.srt")
    assert "旧片名-新译1" in srt_path.read_text(encoding="utf-8")
    assert "旧中文1" not in srt_path.read_text(encoding="utf-8")

    # 2. 仅传 --title：保留原有 synopsis 与 glossary，仅覆盖片名
    seen_contexts.clear()
    seen_seqs.clear()
    res_title = runner.invoke(
        cli_main.app,
        ["retranslate", str(video), "--title", "修订片名", "--force"],
        env=WIDE_ENV,
    )
    assert res_title.exit_code == 0
    assert seen_seqs == [[1, 2, 3]]
    assert seen_contexts[0] == MovieContext(
        title="修订片名",
        synopsis="旧简介",
        glossary=[MovieGlossaryEntry(source="Roma", target="罗马")],
    )
    state_after_title = load_task_state(state_path)
    assert state_after_title is not None
    assert state_after_title.title == "修订片名"
    assert state_after_title.movie_context == seen_contexts[0]

    # 3. 删除原视频后通过状态 JSON 传入新的 --context 文件更新上下文并覆盖重译
    video.unlink()
    assert not video.exists()
    new_ctx_file = tmp_path / "new-context.json"
    new_ctx_file.write_text(
        '{"title": "全新片名", "synopsis": "新简介", '
        '"glossary": [{"source": "Jep", "target": "捷普"}]}',
        encoding="utf-8",
    )
    seen_contexts.clear()
    seen_seqs.clear()
    res_new_ctx = runner.invoke(
        cli_main.app,
        ["retranslate", str(state_path), "--context", str(new_ctx_file), "--force"],
        env=WIDE_ENV,
    )
    assert res_new_ctx.exit_code == 0
    expected_new_ctx = MovieContext(
        title="全新片名",
        synopsis="新简介",
        glossary=[MovieGlossaryEntry(source="Jep", target="捷普")],
    )
    assert seen_seqs == [[1, 2, 3]]
    assert seen_contexts == [expected_new_ctx]
    assert "全新片名-新译3" in srt_path.read_text(encoding="utf-8")
    state_final = load_task_state(state_path)
    assert state_final is not None
    assert state_final.title == "全新片名"
    assert state_final.movie_context == expected_new_ctx
    assert state_final.status == "completed"


@pytest.mark.parametrize("command", ["resume", "retranslate"])
def test_resume_and_retranslate_fail_fast_on_existing_srt_without_mutating_state(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    """验证目标 .srt 已存在且未传 --force 时立即报错退出、不调用 LLM 且不破坏已有译文与上下文。"""
    video = _create_dummy_video(tmp_path, f"guard-{command}.mkv")
    srt_path = video.with_name(f"guard-{command}.zh.srt")
    srt_path.write_text("1\n00:00:00,000 --> 00:00:01,000\n已有字幕\n", encoding="utf-8")
    initial_context = MovieContext(title="原片名", synopsis="原简介")
    state_path = _save_partial_state(
        video,
        isolated_cli_dir,
        translated_count=2,
        total_count=3,
        movie_context=initial_context,
        title="原片名",
    )

    llm_called = False

    class SpyTranslator:
        def translate_batch(
            self,
            batch: list[SubtitleSegment],
            *,
            movie_context: MovieContext | None = None,
            previous_translations: list[SubtitleSegment] | None = None,
        ) -> dict[int, str]:
            nonlocal llm_called
            llm_called = True
            return {seg.seq: f"新译{seg.seq}" for seg in batch}

    monkeypatch.setattr(cli_main, "get_translator", lambda: SpyTranslator())

    args = [command, str(state_path)]
    if command == "retranslate":
        args.extend(["--title", "不应写入的新片名"])

    blocked = runner.invoke(cli_main.app, args, env=WIDE_ENV)
    assert blocked.exit_code == 1
    assert "目标字幕已存在" in blocked.output
    assert not llm_called
    assert "已有字幕" in srt_path.read_text(encoding="utf-8")

    # 校验状态文件中的旧译文与旧上下文完全未被改动
    state_after_block = load_task_state(state_path)
    assert state_after_block is not None
    assert state_after_block.title == "原片名"
    assert state_after_block.movie_context == initial_context
    assert state_after_block.segments[0].translated_text == "旧中文1"
    assert state_after_block.segments[1].translated_text == "旧中文2"

    # 通过 -o 输出到新路径可绕开旧 .srt 顺利导出
    alt_out = tmp_path / "exports" / f"{command}-alt.zh.srt"
    alt_result = runner.invoke(
        cli_main.app,
        [command, str(state_path), "-o", str(alt_out)],
        env=WIDE_ENV,
    )
    assert alt_result.exit_code == 0
    assert llm_called
    assert alt_out.is_file()
    assert "新译3" in alt_out.read_text(encoding="utf-8")


def test_retranslate_sigint_preserves_completed_batch_and_resume_finishes_export(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 retranslate 批次边界收到 SIGINT 返回 130 并保留已译批次，随后 resume 仅补翻剩余批次。"""
    video = _create_dummy_video(tmp_path, "interrupt-retranslate.mkv")
    state_path = _save_partial_state(
        video,
        isolated_cli_dir,
        translated_count=42,
        total_count=42,
    )

    class InterruptFirstBatchTranslator:
        def __init__(self) -> None:
            self.calls = 0

        def translate_batch(
            self,
            batch: list[SubtitleSegment],
            *,
            movie_context: MovieContext | None = None,
            previous_translations: list[SubtitleSegment] | None = None,
        ) -> dict[int, str]:
            self.calls += 1
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(0.05)
            return {seg.seq: f"重译{seg.seq}" for seg in batch}

    interrupting = InterruptFirstBatchTranslator()
    monkeypatch.setattr(cli_main, "get_translator", lambda: interrupting)

    res_cancel = runner.invoke(cli_main.app, ["retranslate", str(state_path)], env=WIDE_ENV)
    assert res_cancel.exit_code == SIGINT_EXIT_CODE
    assert interrupting.calls == 1
    srt_path = video.with_name("interrupt-retranslate.zh.srt")
    assert not srt_path.exists()

    state_mid = load_task_state(state_path)
    assert state_mid is not None
    assert state_mid.status == "cancelled"
    assert sum(1 for seg in state_mid.segments if seg.translated_text) == 40
    assert state_mid.segments[0].translated_text == "重译1"
    assert state_mid.segments[40].translated_text is None

    # 紧接着执行 resume：仅补翻剩余 2 句（seq 41、42）并导出完整纯中文 .srt
    resumed_calls: list[tuple[list[int], list[int]]] = []

    class FinishTranslator:
        def translate_batch(
            self,
            batch: list[SubtitleSegment],
            *,
            movie_context: MovieContext | None = None,
            previous_translations: list[SubtitleSegment] | None = None,
        ) -> dict[int, str]:
            resumed_calls.append(
                (
                    [seg.seq for seg in batch],
                    [seg.seq for seg in (previous_translations or [])],
                )
            )
            return {seg.seq: f"续翻{seg.seq}" for seg in batch}

    monkeypatch.setattr(cli_main, "get_translator", lambda: FinishTranslator())

    res_resume = runner.invoke(cli_main.app, ["resume", str(state_path)], env=WIDE_ENV)
    assert res_resume.exit_code == 0
    assert resumed_calls == [([41, 42], [36, 37, 38, 39, 40])]
    assert srt_path.is_file()
    srt_text = srt_path.read_text(encoding="utf-8")
    assert "重译1" in srt_text
    assert "续翻42" in srt_text
    state_done = load_task_state(state_path)
    assert state_done is not None and state_done.status == "completed"


def _patch_local_gpu_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    *,
    transcribe_segments: list[dict[str, Any]],
    aligned_segments: list[dict[str, Any]],
    demucs_recorded: list[list[str]],
    whisperx_loaded_paths: list[str],
    whisperx_error: Exception | None = None,
    demucs_cancel_sigint: bool = False,
) -> None:
    """在最外边界替换 Demucs 与 torch/whisperx，保持 CLI 与 LocalASRProvider 真实联动。"""
    from app.asr import local as local_module

    monkeypatch.setattr(
        local_module.importlib.util,
        "find_spec",
        lambda name: object() if name == "demucs" else None,
    )

    real_popen = subprocess.Popen

    def fake_popen(cmd: list[str], **kwargs: Any) -> Any:
        demucs_recorded.append(list(cmd))
        if demucs_cancel_sigint:

            def send_sigint_soon() -> None:
                time.sleep(0.1)
                os.kill(os.getpid(), signal.SIGINT)

            threading.Thread(target=send_sigint_soon, daemon=True).start()
            return real_popen([sys.executable, "-c", "import time; time.sleep(30)"], **kwargs)

        out_dir = Path(cmd[cmd.index("-o") + 1])
        input_path = Path(cmd[-1])
        vocals_path = out_dir / "htdemucs" / input_path.stem / "vocals.wav"
        vocals_path.parent.mkdir(parents=True, exist_ok=True)
        vocals_path.write_bytes(b"vocals-separated-wav")

        class _DoneProcess:
            returncode = 0

            def __enter__(self) -> "_DoneProcess":
                return self

            def __exit__(self, *_exc: Any) -> None:
                return None

            def communicate(self) -> tuple[str, str]:
                return "", ""

            def poll(self) -> int:
                return 0

        return _DoneProcess()

    monkeypatch.setattr(local_module.subprocess, "Popen", fake_popen)

    fake_torch = SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: True, empty_cache=lambda: None)
    )

    class _FakeWhisperModel:
        def transcribe(self, _audio: Any, *, language: str = "it") -> dict[str, Any]:
            if whisperx_error is not None:
                raise whisperx_error
            return {"segments": transcribe_segments, "language": language}

    def fake_load_audio(path: str) -> str:
        whisperx_loaded_paths.append(path)
        return path

    fake_whisperx = SimpleNamespace(
        load_audio=fake_load_audio,
        load_model=lambda *_a, **_kw: _FakeWhisperModel(),
        load_align_model=lambda **_kw: ("align-model", {"lang": "it"}),
        align=lambda *_a, **_kw: {"segments": aligned_segments},
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "whisperx", fake_whisperx)


def test_run_local_provider_with_vocal_separation_splits_exports_and_cleans_demucs(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 --provider local --vocal-separation 串联 Demucs、WhisperX、长句切分并清理分离大文件。"""
    video = _create_dummy_video(tmp_path, "nuovo-cinema.mkv")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    def fake_extractor(
        _src: Path,
        output_path: Path,
        track_index: int | None = None,
        cancel_token: Any = None,
        on_progress: Any = None,
    ) -> Path:
        assert track_index == 2
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"raw-16k-wav")
        return output_path

    monkeypatch.setattr(cli_main, "get_audio_extractor", lambda: fake_extractor)

    demucs_recorded: list[list[str]] = []
    whisperx_loaded_paths: list[str] = []
    _patch_local_gpu_boundaries(
        monkeypatch,
        transcribe_segments=[{"start": 0.0, "end": 10.0, "text": "Buonasera. Benvenuti a Roma."}],
        aligned_segments=[
            {
                "start": 0.0,
                "end": 10.0,
                "text": "Buonasera. Benvenuti a Roma.",
                "words": [
                    {"word": "Buonasera.", "start": 0.0, "end": 2.0},
                    {"word": "Benvenuti", "start": 4.0, "end": 5.5},
                    {"word": "a", "start": 5.6, "end": 5.8},
                    {"word": "Roma.", "start": 6.0, "end": 10.0},
                ],
            }
        ],
        demucs_recorded=demucs_recorded,
        whisperx_loaded_paths=whisperx_loaded_paths,
    )

    result = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "local", "--vocal-separation"],
        env=WIDE_ENV,
    )

    assert result.exit_code == 0
    assert "已自动跳过人声分离" not in result.output
    assert "Demucs" in result.output
    assert "词级强制对齐" in result.output
    assert len(demucs_recorded) == 1
    assert len(whisperx_loaded_paths) == 1
    assert whisperx_loaded_paths[0].endswith("demucs/htdemucs/audio/vocals.wav")

    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    # Transcript 落盘后应自动删除临时音轨与 Demucs 分离目录
    assert not paths.tmp_dir.exists()

    state = load_task_state(paths.state_path)
    assert state is not None
    assert state.status == "completed"
    # 超过 7s 的片段应基于词级时间戳与句末标点切分为 2 条
    assert [seg.source_text for seg in state.segments] == ["Buonasera.", "Benvenuti a Roma."]
    srt_path = video.with_name("nuovo-cinema.zh.srt")
    assert srt_path.is_file()
    srt_text = srt_path.read_text(encoding="utf-8")
    assert "中文译文第1句。" in srt_text
    assert "中文译文第2句。" in srt_text
    assert "Buonasera" not in srt_text


def test_run_local_provider_without_vocal_separation_skips_demucs(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 --provider local --no-vocal-separation 跳过 Demucs 直接识别提取音轨。"""
    video = _create_dummy_video(tmp_path, "amarcord.mkv")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    def fake_extractor(
        _src: Path,
        output_path: Path,
        track_index: int | None = None,
        cancel_token: Any = None,
        on_progress: Any = None,
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"raw-16k-wav")
        return output_path

    monkeypatch.setattr(cli_main, "get_audio_extractor", lambda: fake_extractor)

    demucs_recorded: list[list[str]] = []
    whisperx_loaded_paths: list[str] = []
    _patch_local_gpu_boundaries(
        monkeypatch,
        transcribe_segments=[{"start": 0.0, "end": 2.0, "text": "Ciao."}],
        aligned_segments=[
            {
                "start": 0.0,
                "end": 2.0,
                "text": "Ciao.",
                "words": [{"word": "Ciao.", "start": 0.1, "end": 1.8}],
            }
        ],
        demucs_recorded=demucs_recorded,
        whisperx_loaded_paths=whisperx_loaded_paths,
    )

    result = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "local", "--no-vocal-separation"],
        env=WIDE_ENV,
    )

    assert result.exit_code == 0
    assert demucs_recorded == []
    assert len(whisperx_loaded_paths) == 1
    assert whisperx_loaded_paths[0].endswith("audio.wav")
    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    assert not paths.tmp_dir.exists()


def test_run_local_provider_retains_demucs_artifacts_when_whisperx_fails(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 Transcript 落盘前 WhisperX 失败时返回非零退出码并保留 Demucs 分离产物。"""
    video = _create_dummy_video(tmp_path, "ladri-di-biciclette.mkv")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    def fake_extractor(
        _src: Path,
        output_path: Path,
        track_index: int | None = None,
        cancel_token: Any = None,
        on_progress: Any = None,
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"raw-16k-wav")
        return output_path

    monkeypatch.setattr(cli_main, "get_audio_extractor", lambda: fake_extractor)

    demucs_recorded: list[list[str]] = []
    whisperx_loaded_paths: list[str] = []
    _patch_local_gpu_boundaries(
        monkeypatch,
        transcribe_segments=[],
        aligned_segments=[],
        demucs_recorded=demucs_recorded,
        whisperx_loaded_paths=whisperx_loaded_paths,
        whisperx_error=RuntimeError("CUDA out of memory"),
    )

    result = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "local", "--vocal-separation"],
        env=WIDE_ENV,
    )

    assert result.exit_code == 1
    assert "CUDA out of memory" in result.output
    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    assert (paths.tmp_dir / "audio.wav").is_file()
    assert (paths.tmp_dir / "demucs" / "htdemucs" / "audio" / "vocals.wav").is_file()


def test_run_local_provider_sigint_during_demucs_returns_130(
    tmp_path: Path,
    isolated_cli_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 Demucs 执行期间收到 SIGINT 时中止子进程并返回退出码 130。"""
    video = _create_dummy_video(tmp_path, "otto-e-mezzo.mkv")
    monkeypatch.setattr(cli_main, "get_ffprobe_runner", lambda: _fake_multitrack_ffprobe)

    def fake_extractor(
        _src: Path,
        output_path: Path,
        track_index: int | None = None,
        cancel_token: Any = None,
        on_progress: Any = None,
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"raw-16k-wav")
        return output_path

    monkeypatch.setattr(cli_main, "get_audio_extractor", lambda: fake_extractor)

    demucs_recorded: list[list[str]] = []
    whisperx_loaded_paths: list[str] = []
    _patch_local_gpu_boundaries(
        monkeypatch,
        transcribe_segments=[],
        aligned_segments=[],
        demucs_recorded=demucs_recorded,
        whisperx_loaded_paths=whisperx_loaded_paths,
        demucs_cancel_sigint=True,
    )

    result = runner.invoke(
        cli_main.app,
        ["run", str(video), "--provider", "local", "--vocal-separation"],
        env=WIDE_ENV,
    )

    assert result.exit_code == SIGINT_EXIT_CODE
    paths = resolve_task_paths(video, base_dir=isolated_cli_dir)
    state = load_task_state(paths.state_path)
    assert state is not None
    assert state.status == "cancelled"
