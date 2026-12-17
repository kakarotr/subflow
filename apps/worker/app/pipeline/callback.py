import httpx

from app.config import settings
from app.schemas import SaveTranscriptPayload, SubtitleSegment, TaskProgressPayload


class ServerCallbackClient:
    """通过 HTTP 内部接口向 Node 服务端上报任务状态与分句数据的客户端。"""

    def __init__(self, base_url: str | None = None, timeout: float = 10.0) -> None:
        self._base_url = (base_url or settings.server_url).rstrip("/")
        self._timeout = timeout

    def report_progress(self, payload: TaskProgressPayload) -> None:
        """向服务端上报任务阶段进度或终态。"""
        url = f"{self._base_url}/api/internal/tasks/{payload.task_id}/progress"
        body = payload.model_dump(by_alias=True, exclude={"task_id"}, exclude_none=True)
        response = httpx.post(url, json=body, timeout=self._timeout)
        response.raise_for_status()

    def save_transcript(self, task_id: str, segments: list[SubtitleSegment]) -> None:
        """向服务端单事务落库任务识别产出的原始转录分句。"""
        url = f"{self._base_url}/api/internal/tasks/{task_id}/transcript"
        body = SaveTranscriptPayload(segments=segments).model_dump(by_alias=True)
        response = httpx.put(url, json=body, timeout=self._timeout)
        response.raise_for_status()
