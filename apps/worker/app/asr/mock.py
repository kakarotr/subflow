from pathlib import Path

from app.asr.base import ASRProvider
from app.schemas import SubtitleSegment


class MockASRProvider(ASRProvider):
    def transcribe(self, audio_path: Path, language: str = "it") -> list[SubtitleSegment]:
        return [
            SubtitleSegment(
                seq=1,
                start_ms=500,
                end_ms=3200,
                source_text="Buonasera a tutti, benvenuti a Roma.",
            ),
            SubtitleSegment(
                seq=2,
                start_ms=3600,
                end_ms=6800,
                source_text="Non possiamo aspettare ancora a lungo.",
            ),
        ]
