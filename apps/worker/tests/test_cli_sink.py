import os
import signal
import threading
import time
from io import StringIO
from pathlib import Path

import pytest
from rich.console import Console

from app.asr.base import ASRProvider
from app.asr.mock import MockASRProvider
from app.cli.sink import CliPipelineSink, sigint_cancellation
from app.cli.state import load_task_state
from app.pipeline.cancellation import TaskCancellationToken
from app.pipeline.runner import run_subtitle_pipeline
from app.schemas import CliTaskState, CreateTaskRequest, SubtitleSegment


def _make_state(task_id: str = "cli-task-1") -> CliTaskState:
    """构造用于测试的初始 CLI 任务状态。"""
    return CliTaskState(
        task_id=task_id,
        title="roma",
        source_path="/movies/roma.mkv",
        output_path="/movies/roma.zh.srt",
    )


def _wait_until_cancelled(token: TaskCancellationToken, timeout: float = 2.0) -> bool:
    """轮询等待取消令牌在守护线程中置位，避免信号异步回调产生竞态。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if token.is_cancelled:
            return True
        time.sleep(0.01)
    return token.is_cancelled


def test_cli_pipeline_sink_persists_state_and_prints_progress_in_non_tty(
    tmp_path: Path,
) -> None:
    """验证非 TTY 下 CliPipelineSink 实时输出阶段进度并将 Transcript 与完成态落盘。"""
    state_path = tmp_path / "state.json"
    state = _make_state()
    output = StringIO()
    console = Console(file=output, force_terminal=False)

    with CliPipelineSink(state_path, state, console=console) as sink:
        run_subtitle_pipeline(
            task=CreateTaskRequest(task_id=state.task_id, source_path=state.source_path),
            asr_provider=MockASRProvider(),
            sink=sink,
        )

    loaded = load_task_state(state_path)
    assert loaded is not None
    assert loaded.status == "completed"
    assert loaded.progress == 100
    assert loaded.updated_at != ""
    assert len(loaded.segments) == 2
    assert loaded.segments[0].source_text == "Buonasera a tutti, benvenuti a Roma."

    rendered = output.getvalue()
    assert "提取音轨" in rendered
    assert "语音识别" in rendered
    assert "[100%] 已完成" in rendered


def test_cli_pipeline_sink_records_failure_and_propagates_tty_exception(
    tmp_path: Path,
) -> None:
    """验证识别失败时落盘 failed 状态与错误信息，且 TTY 上下文退出不吞异常。"""

    class FailingASRProvider(ASRProvider):
        def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
            raise RuntimeError("mock asr boom")

    state_path = tmp_path / "state.json"
    state = _make_state(task_id="cli-task-fail")
    output = StringIO()
    console = Console(file=output, force_terminal=False)

    with CliPipelineSink(state_path, state, console=console) as sink:
        run_subtitle_pipeline(
            task=CreateTaskRequest(task_id=state.task_id, source_path=state.source_path),
            asr_provider=FailingASRProvider(),
            sink=sink,
        )

    loaded = load_task_state(state_path)
    assert loaded is not None
    assert loaded.status == "failed"
    assert loaded.error_message == "mock asr boom"
    assert loaded.segments == []
    assert "执行失败" in output.getvalue()

    # 验证 TTY 模式下发生未捕获异常时正常清理进度条且向上抛出原异常
    tty_console = Console(file=StringIO(), force_terminal=True)
    with pytest.raises(ValueError, match="boom"):
        with CliPipelineSink(state_path, state, console=tty_console):
            raise ValueError("boom")


def test_sigint_cancellation_aborts_pipeline_and_restores_handler(
    tmp_path: Path,
) -> None:
    """验证首次 SIGINT 触发取消令牌中止流水线、落盘 cancelled 并在退出后恢复原处理器。"""
    original_handler = signal.getsignal(signal.SIGINT)
    state_path = tmp_path / "state.json"
    state = _make_state(task_id="cli-task-cancel")
    token = TaskCancellationToken(state.task_id)
    output = StringIO()
    console = Console(file=output, force_terminal=False)

    class InterruptingASRProvider(ASRProvider):
        def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
            os.kill(os.getpid(), signal.SIGINT)
            assert _wait_until_cancelled(token)
            return [
                SubtitleSegment(
                    seq=1,
                    start_ms=0,
                    end_ms=1000,
                    source_text="Ciao.",
                )
            ]

    with CliPipelineSink(state_path, state, console=console) as sink:
        with sigint_cancellation(token, console=console):
            assert signal.getsignal(signal.SIGINT) is not original_handler
            run_subtitle_pipeline(
                task=CreateTaskRequest(task_id=state.task_id, source_path=state.source_path),
                asr_provider=InterruptingASRProvider(),
                sink=sink,
                cancel_token=token,
            )

    assert signal.getsignal(signal.SIGINT) is original_handler
    loaded = load_task_state(state_path)
    assert loaded is not None
    assert loaded.status == "cancelled"
    assert loaded.segments == []
    assert "收到中断信号" in output.getvalue()


def test_sigint_cancellation_raises_keyboard_interrupt_on_second_signal() -> None:
    """验证二次 SIGINT 立即走默认中断抛出 KeyboardInterrupt，并在退出时恢复原处理器。"""
    original_handler = signal.getsignal(signal.SIGINT)
    token = TaskCancellationToken("cli-task-double-sigint")
    console = Console(file=StringIO(), force_terminal=False)

    with pytest.raises(KeyboardInterrupt):
        with sigint_cancellation(token, console=console):
            os.kill(os.getpid(), signal.SIGINT)
            assert _wait_until_cancelled(token)
            os.kill(os.getpid(), signal.SIGINT)

    assert signal.getsignal(signal.SIGINT) is original_handler


def test_sigint_cancellation_skips_registration_in_worker_thread() -> None:
    """验证在非主线程中进入 sigint_cancellation 不会抛出 ValueError，也不修改主线程处理器。"""
    original_handler = signal.getsignal(signal.SIGINT)
    errors: list[Exception] = []

    def run_in_thread() -> None:
        try:
            with sigint_cancellation(
                TaskCancellationToken("cli-task-thread"),
                console=Console(file=StringIO(), force_terminal=False),
            ):
                pass
        except Exception as exc:
            errors.append(exc)

    worker = threading.Thread(target=run_in_thread)
    worker.start()
    worker.join(timeout=5.0)

    assert not worker.is_alive()
    assert errors == []
    assert signal.getsignal(signal.SIGINT) is original_handler
