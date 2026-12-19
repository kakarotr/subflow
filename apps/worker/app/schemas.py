from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

TaskStatus = Literal[
    "pending",
    "extracting",
    "transcribing",
    "translating",
    "completed",
    "failed",
    "cancelled",
]


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class WordTimestamp(CamelModel):
    start_ms: int
    end_ms: int
    word: str


class SubtitleSegment(CamelModel):
    seq: int
    start_ms: int
    end_ms: int
    source_text: str
    translated_text: str | None = None
    words: list[WordTimestamp] | None = Field(default=None, exclude=True)


class CreateTaskRequest(CamelModel):
    task_id: str
    source_path: str
    audio_track_index: int | None = None


class TaskProgressPayload(CamelModel):
    task_id: str
    status: TaskStatus
    progress: int
    output_path: str | None = None
    error_message: str | None = None
    stage_message: str | None = None


class AudioTrack(CamelModel):
    index: int
    codec: str
    language: str | None = None
    title: str | None = None
    channels: int | None = None
    is_default: bool = False


class ProbeMediaRequest(CamelModel):
    source_path: str = Field(min_length=1)


class MediaProbeResponse(CamelModel):
    source_path: str
    tracks: list[AudioTrack]
    recommended_track_index: int | None = None


class SaveTranscriptPayload(CamelModel):
    segments: list[SubtitleSegment]


class MovieGlossaryEntry(CamelModel):
    source: str = Field(min_length=1)
    target: str = Field(min_length=1)


class MovieContext(CamelModel):
    title: str | None = None
    synopsis: str | None = None
    glossary: list[MovieGlossaryEntry] | None = None


class CliTaskState(CamelModel):
    task_id: str
    title: str
    source_path: str
    output_path: str
    status: TaskStatus = "pending"
    progress: int = 0
    stage_message: str | None = None
    error_message: str | None = None
    audio_track: AudioTrack | None = None
    movie_context: MovieContext | None = None
    segments: list[SubtitleSegment] = Field(default_factory=list)
    updated_at: str = ""
