from typing import Protocol

from app.schemas import SubtitleSegment, TaskProgressPayload


class PipelineSink(Protocol):
    """流水线阶段进度与原始转录分句的输出契约，供 FastAPI 回调与 CLI 共用。"""

    def report_progress(self, payload: TaskProgressPayload) -> None: ...

    def save_transcript(self, task_id: str, segments: list[SubtitleSegment]) -> None: ...


class TranslationSink(PipelineSink, Protocol):
    """支持逐批持久化中文译文的流水线输出契约。"""

    def save_translations(self, task_id: str, translations: dict[int, str]) -> None: ...
