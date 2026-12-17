import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.endpoints.tasks import (
    get_asr_provider,
    get_cancellation_registry,
    get_pipeline_sink,
)
from app.asr.base import ASRProvider
from app.asr.mock import MockASRProvider
from app.main import app
from app.pipeline.callback import ServerCallbackClient
from app.pipeline.cancellation import (
    TaskCancellationRegistry,
    TaskCancellationToken,
    TaskCancelledError,
)
from app.pipeline.runner import run_subtitle_pipeline
from app.schemas import CreateTaskRequest, SubtitleSegment, TaskProgressPayload


class RecordingPipelineSink:
    """记录流水线输出的全部进度与原始转录分句调用的测试替身。"""

    def __init__(self) -> None:
        self.progress_events: list[TaskProgressPayload] = []
        self.saved_transcripts: list[tuple[str, list[SubtitleSegment]]] = []
        self.call_order: list[str] = []

    def report_progress(self, payload: TaskProgressPayload) -> None:
        self.progress_events.append(payload)
        self.call_order.append(f"progress:{payload.status}:{payload.progress}")

    def save_transcript(self, task_id: str, segments: list[SubtitleSegment]) -> None:
        self.saved_transcripts.append((task_id, segments))
        self.call_order.append(f"transcript:{task_id}:{len(segments)}")


class FailingASRProvider(ASRProvider):
    """用于验证识别阶段抛出异常时流水线失败回调行为的测试替身。"""

    def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
        raise RuntimeError("asr engine failed")


@pytest.fixture
def recorder() -> RecordingPipelineSink:
    """提供每个用例独立的输出记录器。"""
    return RecordingPipelineSink()


@pytest.fixture
def client(recorder: RecordingPipelineSink) -> Iterator[TestClient]:
    """提供将 ASR 与输出接收器均覆写为可控测试替身的 FastAPI 测试客户端。"""
    # 覆写 FastAPI 依赖以隔离外部 I/O，并在用例结束后清理
    app.dependency_overrides[get_asr_provider] = MockASRProvider
    app.dependency_overrides[get_pipeline_sink] = lambda: recorder
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_create_task_runs_mock_asr_and_reports_transcript_before_completed(
    client: TestClient,
    recorder: RecordingPipelineSink,
) -> None:
    """验证 POST /tasks 接收任务后按序上报阶段进度、回传分句并在最后上报 completed 终态。"""
    response = client.post(
        "/tasks",
        json={"taskId": "task-1", "sourcePath": "/movies/roma.mkv", "audioTrackIndex": 2},
    )

    assert response.status_code == 202
    assert response.json() == {"accepted": True, "taskId": "task-1"}

    # 验证完整回调顺序：阶段推进 -> Transcript 落库 -> completed 终态
    assert recorder.call_order == [
        "progress:extracting:15",
        "progress:transcribing:45",
        "progress:transcribing:80",
        "transcript:task-1:2",
        "progress:completed:100",
    ]
    assert len(recorder.saved_transcripts) == 1
    saved_task_id, saved_segments = recorder.saved_transcripts[0]
    assert saved_task_id == "task-1"
    assert [seg.model_dump(by_alias=True) for seg in saved_segments] == [
        {
            "seq": 1,
            "startMs": 500,
            "endMs": 3200,
            "sourceText": "Buonasera a tutti, benvenuti a Roma.",
            "translatedText": None,
        },
        {
            "seq": 2,
            "startMs": 3600,
            "endMs": 6800,
            "sourceText": "Non possiamo aspettare ancora a lungo.",
            "translatedText": None,
        },
    ]


def test_create_task_reports_failed_terminal_callback_when_asr_raises(
    recorder: RecordingPipelineSink,
) -> None:
    """验证识别阶段抛出异常时不上报 completed 或分句，并上报 failed 终态以释放服务端锁。"""
    app.dependency_overrides[get_asr_provider] = FailingASRProvider
    app.dependency_overrides[get_pipeline_sink] = lambda: recorder
    try:
        test_client = TestClient(app)
        response = test_client.post(
            "/tasks",
            json={"taskId": "task-fail", "sourcePath": "/movies/broken.mkv"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 202
    assert recorder.saved_transcripts == []
    assert recorder.call_order == [
        "progress:extracting:15",
        "progress:transcribing:45",
        "progress:failed:45",
    ]
    failed_event = recorder.progress_events[-1]
    assert failed_event.task_id == "task-fail"
    assert failed_event.status == "failed"
    assert failed_event.progress == 45
    assert failed_event.error_message == "asr engine failed"


def test_server_callback_client_sends_camel_case_http_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 ServerCallbackClient 发送给服务端内部接口的 URL 与 camelCase JSON 契约。"""
    captured: list[tuple[str, str, dict[str, object]]] = []

    def fake_post(url: str, *, json: dict[str, object], timeout: float) -> httpx.Response:
        captured.append(("POST", url, json))
        return httpx.Response(200, request=httpx.Request("POST", url))

    def fake_put(url: str, *, json: dict[str, object], timeout: float) -> httpx.Response:
        captured.append(("PUT", url, json))
        return httpx.Response(200, request=httpx.Request("PUT", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(httpx, "put", fake_put)

    callback = ServerCallbackClient(base_url="http://127.0.0.1:3001/")
    callback.report_progress(
        TaskProgressPayload(
            task_id="task-9",
            status="transcribing",
            progress=45,
            stage_message="正在识别意大利语语音",
        )
    )
    callback.save_transcript(
        "task-9",
        [
            SubtitleSegment(
                seq=1,
                start_ms=500,
                end_ms=3200,
                source_text="Ciao Roma.",
            )
        ],
    )

    assert captured == [
        (
            "POST",
            "http://127.0.0.1:3001/api/internal/tasks/task-9/progress",
            {
                "status": "transcribing",
                "progress": 45,
                "stageMessage": "正在识别意大利语语音",
            },
        ),
        (
            "PUT",
            "http://127.0.0.1:3001/api/internal/tasks/task-9/transcript",
            {
                "segments": [
                    {
                        "seq": 1,
                        "startMs": 500,
                        "endMs": 3200,
                        "sourceText": "Ciao Roma.",
                        "translatedText": None,
                    }
                ]
            },
        ),
    ]


def test_legacy_jobs_endpoint_is_removed(client: TestClient) -> None:
    """验证旧版 POST /jobs 路由已不再暴露。"""
    response = client.post(
        "/jobs",
        json={"taskId": "task-1", "sourcePath": "/movies/roma.mkv"},
    )

    assert response.status_code == 404


def test_task_progress_payload_supports_cancelled_status_and_camel_case() -> None:
    """验证 TaskProgressPayload 支持 cancelled 状态及 camelCase 序列化。"""
    payload = TaskProgressPayload(task_id="task-1", status="cancelled", progress=40)

    assert payload.model_dump(by_alias=True) == {
        "taskId": "task-1",
        "status": "cancelled",
        "progress": 40,
        "stageMessage": None,
        "outputPath": None,
        "errorMessage": None,
    }


def test_cancel_endpoint_returns_false_for_unknown_task() -> None:
    """验证取消不存在或已结束的任务时安全返回 camelCase 响应且 cancelled 为 False。"""
    registry = TaskCancellationRegistry()
    app.dependency_overrides[get_cancellation_registry] = lambda: registry
    try:
        test_client = TestClient(app)
        response = test_client.post("/tasks/missing-task/cancel")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {"taskId": "missing-task", "cancelled": False}


def test_cancel_running_task_aborts_pipeline_and_reports_cancelled(
    recorder: RecordingPipelineSink,
) -> None:
    """验证运行中任务收到取消请求后中止后续步骤并回调 cancelled，不落库也不上报 completed。"""
    registry = TaskCancellationRegistry()
    entered_asr = threading.Event()
    release_asr = threading.Event()

    class BlockingASRProvider(ASRProvider):
        def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
            entered_asr.set()
            release_asr.wait(timeout=5.0)
            return [
                SubtitleSegment(
                    seq=1,
                    start_ms=0,
                    end_ms=1000,
                    source_text="Ciao.",
                )
            ]

    token = registry.register("task-cancel")
    worker_thread = threading.Thread(
        target=run_subtitle_pipeline,
        kwargs={
            "task": CreateTaskRequest(task_id="task-cancel", source_path="/movies/roma.mkv"),
            "asr_provider": BlockingASRProvider(),
            "sink": recorder,
            "cancel_token": token,
            "cancellation_registry": registry,
        },
    )

    app.dependency_overrides[get_cancellation_registry] = lambda: registry
    try:
        worker_thread.start()
        assert entered_asr.wait(timeout=5.0)

        test_client = TestClient(app)
        response = test_client.post("/tasks/task-cancel/cancel")
        assert response.status_code == 200
        assert response.json() == {"taskId": "task-cancel", "cancelled": True}

        release_asr.set()
        worker_thread.join(timeout=5.0)
        assert not worker_thread.is_alive()
    finally:
        release_asr.set()
        app.dependency_overrides.clear()

    assert recorder.saved_transcripts == []
    assert recorder.call_order == [
        "progress:extracting:15",
        "progress:transcribing:45",
        "progress:cancelled:45",
    ]
    assert registry.cancel("task-cancel") is False


def test_cancel_token_terminates_tracked_subprocess() -> None:
    """验证取消令牌会终止已登记的运行中子进程，并在后续检查抛出 TaskCancelledError。"""
    token = TaskCancellationToken("task-proc")
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])

    def trigger_cancel() -> None:
        token.cancel()

    timer = threading.Timer(0.1, trigger_cancel)
    timer.start()
    try:
        with token.track_process(process):
            process.wait(timeout=5.0)
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5.0)

    assert process.poll() is not None
    with pytest.raises(TaskCancelledError):
        token.check_cancelled()
