import re
import subprocess
import tempfile
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from openai import OpenAI

from app.asr.base import ASRProvider
from app.config import settings
from app.pipeline.audio import FfmpegNotFoundError, probe_media_duration_ms
from app.pipeline.cancellation import TaskCancellationToken
from app.schemas import SubtitleSegment, WordTimestamp

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
TARGET_CHUNK_MS = 20 * 60 * 1000
MIN_CHUNK_MS = 10 * 60 * 1000
_SILENCE_END_RE = re.compile(
    r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)\s*\|\s*silence_duration:\s*([0-9]+(?:\.[0-9]+)?)"
)


class CloudASRError(Exception):
    """云端 ASR 切片或识别失败时抛出的异常。"""


def _run_cancellable_ffmpeg(
    cmd: list[str],
    cancel_token: TaskCancellationToken | None = None,
) -> tuple[int, str]:
    """执行 ffmpeg 子进程并联动取消令牌，返回退出码与 stderr 文本。"""
    if cancel_token is not None:
        cancel_token.check_cancelled()

    try:
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:
        raise FfmpegNotFoundError("未检测到 ffmpeg，请确认已安装 FFmpeg 并加入 PATH") from exc

    track_ctx = cancel_token.track_process(process) if cancel_token is not None else nullcontext()
    with process, track_ctx:
        _, stderr = process.communicate()
        returncode = process.returncode

    # 优先检查取消状态，避免被终止的子进程误判为失败
    if cancel_token is not None:
        cancel_token.check_cancelled()

    return returncode, stderr or ""


def _detect_silence_midpoints_ms(
    audio_path: Path,
    cancel_token: TaskCancellationToken | None = None,
) -> list[int]:
    """调用 ffmpeg silencedetect 扫描静音区间并返回各静音段中点（毫秒）。"""
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-i",
        str(audio_path),
        "-af",
        "silencedetect=noise=-35dB:d=0.5",
        "-f",
        "null",
        "-",
    ]
    returncode, stderr = _run_cancellable_ffmpeg(cmd, cancel_token=cancel_token)
    if returncode != 0:
        return []

    midpoints: list[int] = []
    for match in _SILENCE_END_RE.finditer(stderr):
        end_sec = float(match.group(1))
        duration_sec = float(match.group(2))
        midpoint_ms = round((end_sec - duration_sec / 2.0) * 1000)
        if midpoint_ms > 0:
            midpoints.append(midpoint_ms)
    return midpoints


def _plan_chunk_ranges(
    total_ms: int,
    silence_points_ms: list[int],
    target_chunk_ms: int = TARGET_CHUNK_MS,
    min_chunk_ms: int = MIN_CHUNK_MS,
) -> list[tuple[int, int]]:
    """优先沿静音中点规划切片区间，窗口内无合适静音点时按固定时长兜底。"""
    if total_ms <= 0:
        return []
    if total_ms <= target_chunk_ms:
        return [(0, total_ms)]

    sorted_points = sorted(point for point in silence_points_ms if 0 < point < total_ms)
    ranges: list[tuple[int, int]] = []
    cursor = 0

    while total_ms - cursor > target_chunk_ms:
        window_start = cursor + min_chunk_ms
        window_end = cursor + target_chunk_ms
        candidates = [point for point in sorted_points if window_start <= point <= window_end]
        split_at = candidates[-1] if candidates else window_end
        ranges.append((cursor, split_at))
        cursor = split_at

    if cursor < total_ms:
        ranges.append((cursor, total_ms))

    return ranges


def _export_mp3_chunk(
    audio_path: Path,
    output_path: Path,
    start_ms: int,
    end_ms: int,
    cancel_token: TaskCancellationToken | None = None,
) -> Path:
    """将指定时间区间裁剪并压缩为 16kHz 单声道 64kbps MP3 切片。"""
    duration_sec = max((end_ms - start_ms) / 1000.0, 0.001)
    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-v",
        "error",
        "-ss",
        f"{start_ms / 1000.0:.3f}",
        "-t",
        f"{duration_sec:.3f}",
        "-i",
        str(audio_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "64k",
        str(output_path),
    ]
    returncode, stderr = _run_cancellable_ffmpeg(cmd, cancel_token=cancel_token)
    if returncode != 0:
        detail = stderr.strip()[:300] or f"exit code {returncode}"
        raise CloudASRError(f"ffmpeg 切分云端音频失败: {detail}")

    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise CloudASRError(f"ffmpeg 未生成有效音频切片: {output_path}")

    return output_path


class CloudASRProvider(ASRProvider):
    """基于 OpenAI 兼容 Whisper 协议的云端语音识别提供方（支持长音频自动切片与偏移还原）。"""

    requires_audio_extraction: bool = True

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        client: Any | None = None,
        max_upload_bytes: int = MAX_UPLOAD_BYTES,
    ) -> None:
        """初始化云端 ASR 配置与客户端；未注入外部客户端时执行 Fail-fast 配置校验。"""
        self.base_url = (settings.asr_cloud_base_url if base_url is None else base_url).strip()
        self.api_key = (settings.asr_cloud_api_key if api_key is None else api_key).strip()
        self.model = (settings.asr_cloud_model if model is None else model).strip()
        self.max_upload_bytes = max_upload_bytes

        if client is not None:
            self._client = client
            return

        if not self.base_url:
            raise ValueError("使用 cloud 模式前请配置 ASR_CLOUD_BASE_URL")
        if not self.api_key:
            raise ValueError("使用 cloud 模式前请配置 ASR_CLOUD_API_KEY")
        if not self.model:
            raise ValueError("使用 cloud 模式前请配置 ASR_CLOUD_MODEL")

        self._client = OpenAI(base_url=self.base_url, api_key=self.api_key)

    def _prepare_chunks(
        self,
        audio_path: Path,
        chunks_dir: Path,
        cancel_token: TaskCancellationToken | None = None,
    ) -> list[tuple[Path, int]]:
        """对超过体积上限的音频按静音点或固定时长切分为 ≤ max_upload_bytes 的 MP3 切片。"""
        total_ms = probe_media_duration_ms(audio_path)
        if not total_ms:
            raise CloudASRError(f"无法获取超长音频时长以执行切片: {audio_path}")

        silence_points = _detect_silence_midpoints_ms(audio_path, cancel_token=cancel_token)
        pending_ranges = _plan_chunk_ranges(total_ms, silence_points)
        chunks_dir.mkdir(parents=True, exist_ok=True)

        chunks: list[tuple[Path, int]] = []
        chunk_idx = 0
        while pending_ranges:
            start_ms, end_ms = pending_ranges.pop(0)
            chunk_path = chunks_dir / f"chunk_{chunk_idx:03d}.mp3"
            _export_mp3_chunk(
                audio_path,
                chunk_path,
                start_ms,
                end_ms,
                cancel_token=cancel_token,
            )

            # 兜底：若单个切片体积仍超上限则二分该区间重切
            if chunk_path.stat().st_size > self.max_upload_bytes:
                if end_ms - start_ms < 2_000:
                    raise CloudASRError(f"单个音频切片仍超过上传体积上限: {chunk_path}")
                mid_ms = (start_ms + end_ms) // 2
                chunk_path.unlink(missing_ok=True)
                pending_ranges.insert(0, (mid_ms, end_ms))
                pending_ranges.insert(0, (start_ms, mid_ms))
                continue

            chunks.append((chunk_path, start_ms))
            chunk_idx += 1

        return chunks

    def _transcribe_single_file(
        self,
        chunk_path: Path,
        *,
        language: str,
        offset_ms: int,
    ) -> list[SubtitleSegment]:
        """调用远端 Whisper 接口识别单个音频文件并叠加切片起始偏移。"""
        # 显式使用上下文管理器关闭文件句柄，避免 Windows 下清理临时文件被占用
        with chunk_path.open("rb") as audio_file:
            response = self._client.audio.transcriptions.create(
                file=audio_file,
                model=self.model,
                language=language,
                response_format="verbose_json",
                timestamp_granularities=["word", "segment"],
                temperature=0.0,
            )

        raw_segments = getattr(response, "segments", None) or []
        raw_words = getattr(response, "words", None) or []
        chunk_words = [
            WordTimestamp(
                start_ms=word_start,
                end_ms=max(word_start, round(float(raw_word.end) * 1000) + offset_ms),
                word=word_text,
            )
            for raw_word in raw_words
            if (word_text := (getattr(raw_word, "word", "") or "").strip())
            and (word_start := max(0, round(float(raw_word.start) * 1000) + offset_ms)) >= 0
        ]

        parsed: list[SubtitleSegment] = []
        word_cursor = 0
        for raw_seg in raw_segments:
            text = (getattr(raw_seg, "text", "") or "").strip()
            if not text:
                continue

            # Whisper 返回的时间戳单位为浮点秒，需转换为毫秒并叠加当前切片偏移
            start_ms = max(0, round(float(raw_seg.start) * 1000) + offset_ms)
            end_ms = max(start_ms, round(float(raw_seg.end) * 1000) + offset_ms)

            # 按词中点将当前切片的词级时间戳顺序归属到对应片段，供后续长句切分使用
            seg_words: list[WordTimestamp] = []
            while word_cursor < len(chunk_words):
                candidate = chunk_words[word_cursor]
                mid_ms = (candidate.start_ms + candidate.end_ms) // 2
                if mid_ms > end_ms:
                    break
                if mid_ms < start_ms:
                    word_cursor += 1
                    continue
                seg_words.append(candidate)
                word_cursor += 1

            parsed.append(
                SubtitleSegment(
                    seq=0,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    source_text=text,
                    words=seg_words or None,
                )
            )
        return parsed

    def transcribe(
        self,
        audio_path: Path,
        language: str = "it",
        *,
        cancel_token: TaskCancellationToken | None = None,
        work_dir: Path | None = None,
        on_progress: Callable[[float], None] | None = None,
    ) -> list[SubtitleSegment]:
        """识别音频并返回带全局毫秒时间戳的字幕片段；超限音频自动切片识别并拼接。"""
        if cancel_token is not None:
            cancel_token.check_cancelled()

        if not audio_path.is_file():
            raise CloudASRError(f"待识别音频文件不存在: {audio_path}")

        # 体积在安全阈值内直接单次上传；超限时切分为 ≤ 20MB 压缩切片逐片识别
        if audio_path.stat().st_size <= self.max_upload_bytes:
            segments = self._transcribe_single_file(audio_path, language=language, offset_ms=0)
            if on_progress is not None:
                on_progress(1.0)
            return [
                seg.model_copy(update={"seq": idx}) for idx, seg in enumerate(segments, start=1)
            ]

        temp_ctx = (
            nullcontext(work_dir / "cloud-chunks")
            if work_dir is not None
            else tempfile.TemporaryDirectory(prefix="subflow-cloud-chunks-")
        )
        with temp_ctx as chunks_dir_raw:
            chunks_dir = Path(chunks_dir_raw)
            chunks = self._prepare_chunks(audio_path, chunks_dir, cancel_token=cancel_token)

            merged: list[SubtitleSegment] = []
            total_chunks = len(chunks)
            for idx, (chunk_path, offset_ms) in enumerate(chunks, start=1):
                if cancel_token is not None:
                    cancel_token.check_cancelled()

                chunk_segments = self._transcribe_single_file(
                    chunk_path,
                    language=language,
                    offset_ms=offset_ms,
                )
                merged.extend(chunk_segments)
                if on_progress is not None and total_chunks > 0:
                    on_progress(idx / total_chunks)

        return [seg.model_copy(update={"seq": idx}) for idx, seg in enumerate(merged, start=1)]
