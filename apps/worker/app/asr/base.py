from abc import ABC, abstractmethod
from pathlib import Path

from app.schemas import SubtitleSegment


class ASRProvider(ABC):
    requires_audio_extraction: bool = False

    @abstractmethod
    def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
        """识别指定音频，返回带秒级时间戳的原始语言字幕片段。"""
