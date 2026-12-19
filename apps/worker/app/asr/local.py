import gc
import importlib.util
import subprocess
import sys
import tempfile
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from app.asr.base import ASRProvider
from app.config import settings
from app.pipeline.cancellation import TaskCancellationToken
from app.schemas import SubtitleSegment, WordTimestamp

_GPU_SYNC_HINT = (
    "请先在 Windows 11 运行机执行 `pnpm --filter @subflow/worker sync:gpu` 安装本地 GPU 依赖"
)
_DEMUCS_MODEL_NAME = "htdemucs"
_DEMUCS_PROGRESS_WEIGHT = 0.35


class LocalASRError(Exception):
    """本地 GPU ASR 依赖缺失、人声分离或识别失败时抛出的异常。"""


def _release_gpu_memory(torch_module: Any, device: str) -> None:
    """回收 Python 对象并按需清理 CUDA 缓存，降低多模型串联时的显存峰值。"""
    gc.collect()
    cuda = getattr(torch_module, "cuda", None)
    if (
        device.startswith("cuda")
        and cuda is not None
        and callable(getattr(cuda, "is_available", None))
        and cuda.is_available()
        and callable(getattr(cuda, "empty_cache", None))
    ):
        cuda.empty_cache()


def _to_ms(value: Any) -> int | None:
    """将浮点秒时间戳安全转换为非负毫秒整数，无效值返回 None。"""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return max(0, round(float(value) * 1000))


def _interpolate_segment_words(
    raw_words: list[dict[str, Any]],
    seg_start_ms: int,
    seg_end_ms: int,
) -> list[WordTimestamp] | None:
    """转换词级时间戳；对 Wav2Vec2 偶发缺省的数字/标点词按相邻边界插值保留。"""
    entries: list[tuple[str, int | None, int | None]] = []
    for raw_word in raw_words:
        if not isinstance(raw_word, dict):
            continue
        word_text = str(raw_word.get("word") or "").strip()
        if not word_text:
            continue
        start_ms = _to_ms(raw_word.get("start"))
        end_ms = _to_ms(raw_word.get("end"))
        if start_ms is not None and end_ms is not None and end_ms < start_ms:
            end_ms = start_ms
        entries.append((word_text, start_ms, end_ms))

    if not entries:
        return None

    # 若全部词均缺少时间戳，则无法做可靠词级切分，回退为句级时间戳
    if all(start is None and end is None for _, start, end in entries):
        return None

    resolved: list[WordTimestamp] = []
    total = len(entries)
    for idx, (word_text, start_ms, end_ms) in enumerate(entries):
        if start_ms is None or end_ms is None:
            left_bound = resolved[-1].end_ms if resolved else seg_start_ms
            right_bound = seg_end_ms
            missing_run_len = 1
            for lookahead in range(idx + 1, total):
                next_start = entries[lookahead][1]
                next_end = entries[lookahead][2]
                if next_start is not None:
                    right_bound = max(left_bound, next_start)
                    break
                if next_end is not None:
                    right_bound = max(left_bound, next_end)
                    break
                missing_run_len += 1

            span = max(0, right_bound - left_bound)
            if start_ms is None and end_ms is None:
                start_ms = left_bound
                end_ms = left_bound + (span // missing_run_len if missing_run_len > 0 else 0)
            elif start_ms is None:
                start_ms = min(left_bound, end_ms)
            else:
                end_ms = max(start_ms, right_bound)

        end_ms = max(start_ms, end_ms)
        resolved.append(WordTimestamp(start_ms=start_ms, end_ms=end_ms, word=word_text))

    return resolved or None


def _parse_aligned_segments(raw_segments: list[dict[str, Any]]) -> list[SubtitleSegment]:
    """将 WhisperX 对齐输出转换为 1-based 连续序号的 SubtitleSegment 列表。"""
    parsed: list[SubtitleSegment] = []
    for raw_seg in raw_segments:
        if not isinstance(raw_seg, dict):
            continue
        text = str(raw_seg.get("text") or "").strip()
        if not text:
            continue

        start_ms = _to_ms(raw_seg.get("start")) or 0
        raw_end_ms = _to_ms(raw_seg.get("end"))
        end_ms = max(start_ms, raw_end_ms if raw_end_ms is not None else start_ms)

        raw_words = raw_seg.get("words")
        words = (
            _interpolate_segment_words(raw_words, start_ms, end_ms)
            if isinstance(raw_words, list)
            else None
        )
        parsed.append(
            SubtitleSegment(
                seq=len(parsed) + 1,
                start_ms=start_ms,
                end_ms=end_ms,
                source_text=text,
                words=words,
            )
        )
    return parsed


def _separate_vocals_with_demucs(
    audio_path: Path,
    output_dir: Path,
    *,
    device: str,
    cancel_token: TaskCancellationToken | None = None,
    on_progress: Callable[[float], None] | None = None,
    on_stage: Callable[[str], None] | None = None,
) -> Path:
    """调用 Demucs 子进程分离人声轨，支持取消中止并在退出后自动释放显存。"""
    if cancel_token is not None:
        cancel_token.check_cancelled()

    # 使用 find_spec 探测依赖，避免在缺少环境或探测阶段触发 torch/demucs 顶层导入
    if importlib.util.find_spec("demucs") is None:
        raise LocalASRError(f"启用人声分离需要安装 demucs 依赖。{_GPU_SYNC_HINT}")

    output_dir.mkdir(parents=True, exist_ok=True)
    if on_stage is not None:
        on_stage("正在使用 Demucs 执行人声分离")
    if on_progress is not None:
        on_progress(0.05)

    cmd = [
        sys.executable,
        "-m",
        "demucs",
        "--two-stems",
        "vocals",
        "-n",
        _DEMUCS_MODEL_NAME,
        "-d",
        device,
        "-o",
        str(output_dir),
        str(audio_path),
    ]
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    track_ctx = cancel_token.track_process(process) if cancel_token is not None else nullcontext()
    with process, track_ctx:
        _, stderr = process.communicate()
        returncode = process.returncode

    # 优先检查取消状态，防止被终止的 Demucs 子进程误判为运行失败
    if cancel_token is not None:
        cancel_token.check_cancelled()

    if returncode != 0:
        detail = (stderr or "").strip()[:300] or f"exit code {returncode}"
        raise LocalASRError(f"Demucs 人声分离失败: {detail}")

    vocals_path = output_dir / _DEMUCS_MODEL_NAME / audio_path.stem / "vocals.wav"
    if not vocals_path.is_file() or vocals_path.stat().st_size == 0:
        raise LocalASRError(f"Demucs 未生成有效人声轨: {vocals_path}")

    if on_progress is not None:
        on_progress(_DEMUCS_PROGRESS_WEIGHT)
    return vocals_path


def _transcribe_with_whisperx(
    audio_path: Path,
    *,
    model_name: str,
    device: str,
    compute_type: str,
    language: str,
    cancel_token: TaskCancellationToken | None = None,
    on_progress: Callable[[float], None] | None = None,
    on_stage: Callable[[str], None] | None = None,
    progress_start: float = 0.0,
) -> list[SubtitleSegment]:
    """延迟导入 torch/whisperx，执行转录与意大利语 Wav2Vec2 词级对齐并回收显存。"""
    if cancel_token is not None:
        cancel_token.check_cancelled()

    try:
        import torch
        import whisperx
    except ImportError as exc:
        raise LocalASRError(
            f"缺少本地 GPU 依赖（torch / whisperx）：{exc}。{_GPU_SYNC_HINT}"
        ) from exc

    def _emit_stage(message: str, ratio: float) -> None:
        if on_stage is not None:
            on_stage(message)
        if on_progress is not None:
            scaled = progress_start + (1.0 - progress_start) * min(max(ratio, 0.0), 1.0)
            on_progress(scaled)

    _emit_stage("正在使用 WhisperX 加载音频并识别意大利语语音", 0.1)
    audio = whisperx.load_audio(str(audio_path))

    asr_model: Any | None = None
    try:
        asr_model = whisperx.load_model(
            model_name,
            device=device,
            compute_type=compute_type,
            language=language,
            vad_method="silero",
        )
        result = asr_model.transcribe(audio, language=language)
    finally:
        # 无论识别成功、失败还是取消，都尽快释放 ASR 模型以腾出显存给对齐模型
        del asr_model
        _release_gpu_memory(torch, device)

    raw_segments = result.get("segments") or [] if isinstance(result, dict) else []
    if cancel_token is not None:
        cancel_token.check_cancelled()

    if not raw_segments:
        if on_progress is not None:
            on_progress(1.0)
        return []

    _emit_stage("正在执行意大利语词级强制对齐", 0.7)
    align_model: Any | None = None
    try:
        align_model, metadata = whisperx.load_align_model(language_code=language, device=device)
        aligned_result = whisperx.align(
            raw_segments,
            align_model,
            metadata,
            audio,
            device,
            return_char_alignments=False,
        )
    finally:
        del align_model
        _release_gpu_memory(torch, device)

    if cancel_token is not None:
        cancel_token.check_cancelled()

    aligned_segments = (
        aligned_result.get("segments") or [] if isinstance(aligned_result, dict) else []
    )
    segments = _parse_aligned_segments(aligned_segments)
    if on_progress is not None:
        on_progress(1.0)
    return segments


class LocalASRProvider(ASRProvider):
    """基于 Demucs（可选）与 WhisperX 的本地高精度语音识别提供方（全延迟导入）。"""

    requires_audio_extraction: bool = True

    def __init__(
        self,
        *,
        model: str | None = None,
        device: str | None = None,
        compute_type: str | None = None,
        enable_vocal_separation: bool | None = None,
    ) -> None:
        """读取本地 ASR 与人声分离配置，不在此阶段导入任何 GPU 依赖。"""
        self.model = (settings.asr_model if model is None else model).strip()
        self.device = (settings.asr_device if device is None else device).strip()
        self.compute_type = (
            settings.asr_compute_type if compute_type is None else compute_type
        ).strip()
        self.enable_vocal_separation = (
            settings.enable_vocal_separation
            if enable_vocal_separation is None
            else enable_vocal_separation
        )

    def transcribe(
        self,
        audio_path: Path,
        language: str = "it",
        *,
        cancel_token: TaskCancellationToken | None = None,
        work_dir: Path | None = None,
        on_progress: Callable[[float], None] | None = None,
        on_stage: Callable[[str], None] | None = None,
    ) -> list[SubtitleSegment]:
        """执行本地语音识别（可选 Demucs 分离 + WhisperX 与词级强制对齐）。"""
        if cancel_token is not None:
            cancel_token.check_cancelled()

        if not audio_path.is_file():
            raise LocalASRError(f"待识别音频文件不存在: {audio_path}")

        if not self.enable_vocal_separation:
            return _transcribe_with_whisperx(
                audio_path,
                model_name=self.model,
                device=self.device,
                compute_type=self.compute_type,
                language=language,
                cancel_token=cancel_token,
                on_progress=on_progress,
                on_stage=on_stage,
                progress_start=0.0,
            )

        # 分离结果优先写入 work_dir/demucs，便于 Transcript 落盘后由流水线自动清理
        demucs_ctx = (
            nullcontext(work_dir / "demucs")
            if work_dir is not None
            else tempfile.TemporaryDirectory(prefix="subflow-demucs-")
        )
        with demucs_ctx as demucs_dir_raw:
            vocals_path = _separate_vocals_with_demucs(
                audio_path,
                Path(demucs_dir_raw),
                device=self.device,
                cancel_token=cancel_token,
                on_progress=on_progress,
                on_stage=on_stage,
            )
            return _transcribe_with_whisperx(
                vocals_path,
                model_name=self.model,
                device=self.device,
                compute_type=self.compute_type,
                language=language,
                cancel_token=cancel_token,
                on_progress=on_progress,
                on_stage=on_stage,
                progress_start=_DEMUCS_PROGRESS_WEIGHT,
            )
