import signal
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import FrameType, TracebackType
from typing import Self

from rich.console import Console
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TaskProgressColumn,
    TextColumn,
)

from app.cli.state import save_task_state
from app.pipeline.cancellation import TaskCancellationToken
from app.schemas import CliTaskState, SubtitleSegment, TaskProgressPayload, TaskStatus

STAGE_LABELS: dict[TaskStatus, str] = {
    "pending": "等待开始",
    "extracting": "提取音轨",
    "transcribing": "语音识别",
    "translating": "中文翻译",
    "completed": "已完成",
    "cancelled": "已取消",
    "failed": "执行失败",
}

SIGINT_EXIT_CODE = 130


class CliPipelineSink:
    """CLI 流水线输出适配器：同步渲染终端进度并将状态原子落盘到本地 JSON"""

    def __init__(
        self,
        state_path: Path,
        state: CliTaskState,
        console: Console | None = None,
    ) -> None:
        self.state_path = state_path
        self.state = state
        self._console = console or Console()
        self._progress: Progress | None = None
        self._progress_task_id: TaskID | None = None

    def __enter__(self) -> Self:
        """进入上下文时在交互终端启动 Rich 进度条"""
        # 仅在真实 TTY 下启用动态进度条，非 TTY（如测试或管道）降级为逐行输出
        if self._console.is_terminal:
            self._progress = Progress(
                SpinnerColumn(),
                TextColumn("[bold cyan]{task.description}"),
                BarColumn(),
                TaskProgressColumn(),
                console=self._console,
            )
            self._progress.start()
            self._progress_task_id = self._progress.add_task(
                STAGE_LABELS[self.state.status],
                total=100,
                completed=self.state.progress,
            )
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """无论正常结束还是异常中断，退出时都停止进度条并恢复终端状态"""
        if self._progress is not None:
            self._progress.stop()
            self._progress = None
            self._progress_task_id = None

    def report_progress(self, payload: TaskProgressPayload) -> None:
        """更新内存状态并落盘，同时刷新终端进度展示"""
        self.state.status = payload.status
        self.state.progress = payload.progress
        self.state.stage_message = payload.stage_message
        self.state.error_message = payload.error_message
        if payload.output_path is not None:
            self.state.output_path = payload.output_path

        save_task_state(self.state_path, self.state)

        label = STAGE_LABELS.get(payload.status, payload.status)
        description = f"{label}: {payload.stage_message}" if payload.stage_message else label

        if self._progress is not None and self._progress_task_id is not None:
            self._progress.update(
                self._progress_task_id,
                completed=payload.progress,
                description=description,
            )
        else:
            self._console.print(f"[{payload.progress:>3d}%] {description}")

    def save_transcript(self, task_id: str, segments: list[SubtitleSegment]) -> None:
        """将识别产出的原始转录分句写入本地任务状态 JSON"""
        self.state.segments = list(segments)
        save_task_state(self.state_path, self.state)

    def save_translations(self, task_id: str, translations: dict[int, str]) -> None:
        """将单批中文译文按 seq 合并写入内存状态并原子落盘到本地 JSON。"""
        for segment in self.state.segments:
            if segment.seq in translations:
                segment.translated_text = translations[segment.seq]
        save_task_state(self.state_path, self.state)


@contextmanager
def sigint_cancellation(
    token: TaskCancellationToken,
    console: Console | None = None,
) -> Iterator[None]:
    """在主线程中绑定 SIGINT，首次 Ctrl+C 优雅触发取消令牌，二次 Ctrl+C 强制中断。"""
    # Python 仅允许主线程注册信号处理器，子线程场景直接跳过避免抛出 ValueError
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    active_console = console or Console()
    interrupted = False
    previous_handler = signal.getsignal(signal.SIGINT)

    def handle_sigint(signum: int, frame: FrameType | None) -> None:
        nonlocal interrupted
        if not interrupted:
            interrupted = True
            active_console.print(
                "\n[yellow]收到中断信号，正在安全停止当前任务（再次按 Ctrl+C 强制退出）...[/yellow]"
            )
            # 在守护线程中触发 cancel，避免信号处理器内重入锁或阻塞等待子进程退出
            threading.Thread(target=token.cancel, daemon=True).start()
            return

        # 二次 Ctrl+C 立即走默认中断，防止阻塞调用导致终端无法退出
        signal.default_int_handler(signum, frame)

    signal.signal(signal.SIGINT, handle_sigint)
    try:
        yield
    finally:
        # 无论成功、失败还是中断，退出时都还原原信号处理器，避免污染后续测试或调用
        signal.signal(signal.SIGINT, previous_handler)
