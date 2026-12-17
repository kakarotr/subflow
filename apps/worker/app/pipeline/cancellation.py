import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any


class TaskCancelledError(Exception):
    """任务收到手动取消信号后抛出的中断异常。"""


def _terminate_process(process: subprocess.Popen[Any], timeout: float = 3.0) -> None:
    """安全终止正在执行的外部子进程：先 terminate，超时再强杀 kill。"""
    if process.poll() is not None:
        return

    try:
        process.terminate()
    except OSError:
        # 进程可能在检查与发送信号之间刚好退出
        return

    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
            process.wait(timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            pass


class TaskCancellationToken:
    """单个任务的取消令牌, 持有独立取消事件与当前活动子进程引用"""

    def __init__(self, task_id: str) -> None:
        self.task_id = task_id
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._process: subprocess.Popen[Any] | None = None

    @property
    def is_cancelled(self) -> bool:
        """返回当前任务是否被取消"""
        return self._event.is_set()

    def check_cancelled(self) -> None:
        """若任务已收到取消信号则立即抛出 TaskCancelledError。"""
        if self._event.is_set():
            raise TaskCancelledError(f"任务已取消: {self.task_id}")

    def cancel(self) -> None:
        """置位取消事件，并终止当前登记的活动子进程。"""
        with self._lock:
            self._event.set()
            process = self._process

        if process is not None:
            _terminate_process(process)

    @contextmanager
    def track_process(self, process: subprocess.Popen[Any]) -> Iterator[subprocess.Popen[Any]]:
        """登记当前阶段启动的子进程并在退出时自动解绑，供 ffmpeg 等外部命令复用。"""
        with self._lock:
            if self._event.is_set():
                should_terminate = True
            else:
                self._process = process
                should_terminate = False

        if should_terminate:
            _terminate_process(process)
            raise TaskCancelledError(f"任务已取消: {self.task_id}")

        try:
            yield process
        finally:
            with self._lock:
                if self._process is process:
                    self._process = None


class TaskCancellationRegistry:
    """按 task_id 管理所有运行中任务取消令牌的线程安全注册表。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tokens: dict[str, TaskCancellationToken] = {}

    def register(self, task_id: str) -> TaskCancellationToken:
        """为指定任务创建并登记独立的取消令牌。"""
        token = TaskCancellationToken(task_id)
        with self._lock:
            self._tokens[task_id] = token
        return token

    def cancel(self, task_id: str) -> bool:
        """触发指定任务的取消信号；若任务当前未在运行则返回 False。"""
        with self._lock:
            token = self._tokens.get(task_id)

        if token is None:
            return False

        token.cancel()
        return True

    def unregister(self, task_id: str, token: TaskCancellationToken | None = None) -> None:
        """在任务结束时移除其取消令牌，避免内存泄漏。"""
        with self._lock:
            current = self._tokens.get(task_id)
            if current is not None and (token is None or current is token):
                self._tokens.pop(task_id, None)


task_cancellation_registry = TaskCancellationRegistry()
