import inspect
import logging
import shutil
from pathlib import Path
from typing import Any

from app.asr.base import ASRProvider
from app.asr.factory import create_asr_provider
from app.config import settings
from app.pipeline.audio import AudioExtractor, extract_audio_track
from app.pipeline.callback import ServerCallbackClient
from app.pipeline.cancellation import (
    TaskCancellationRegistry,
    TaskCancellationToken,
    TaskCancelledError,
    task_cancellation_registry,
)
from app.pipeline.segmentation import split_long_segments
from app.pipeline.sink import PipelineSink
from app.pipeline.subtitle import export_chinese_srt
from app.pipeline.translator import DEFAULT_BATCH_SIZE, SubtitleTranslator, translate_segments
from app.schemas import (
    CreateTaskRequest,
    MovieContext,
    SubtitleSegment,
    TaskProgressPayload,
    TaskStatus,
)

logger = logging.getLogger(__name__)


def run_subtitle_pipeline(
    task: CreateTaskRequest,
    asr_provider: ASRProvider | None = None,
    sink: PipelineSink | None = None,
    cancel_token: TaskCancellationToken | None = None,
    cancellation_registry: TaskCancellationRegistry | None = None,
    work_dir: Path | None = None,
    audio_extractor: AudioExtractor | None = None,
    translator: SubtitleTranslator | None = None,
    movie_context: MovieContext | None = None,
    output_path: Path | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> None:
    """
    执行字幕生成流水线并通过 PipelineSink 上报进度与产物：
    1. audio.py: 按需调用 ffmpeg 提取 16kHz 单声道音轨
    2. asr/: 意大利语语音识别（mock / cloud / local）
    3. segmentation.py: 统一长句切分并在落盘 Transcript 后自动清理临时音频
    4. translator.py / subtitle.py: 可选执行分批意→中翻译与纯中文 .srt 导出
    """
    logger.info("Received subtitle task: task_id=%s, source=%s", task.task_id, task.source_path)

    # 优先使用注入依赖，否则按默认配置创建实例
    provider = asr_provider or create_asr_provider()
    active_sink = sink or ServerCallbackClient()
    registry = (
        cancellation_registry if cancellation_registry is not None else task_cancellation_registry
    )
    token = cancel_token if cancel_token is not None else registry.register(task.task_id)
    last_progress = 0

    def report(
        status: TaskStatus,
        progress: int,
        stage_message: str | None = None,
        output_path: str | None = None,
        error_message: str | None = None,
    ) -> None:
        nonlocal last_progress
        last_progress = progress
        active_sink.report_progress(
            TaskProgressPayload(
                task_id=task.task_id,
                status=status,
                progress=progress,
                stage_message=stage_message,
                output_path=output_path,
                error_message=error_message,
            )
        )

    should_extract = audio_extractor is not None or provider.requires_audio_extraction
    active_work_dir = (
        work_dir
        if work_dir is not None
        else (settings.resolved_data_dir / "tmp" / task.task_id if should_extract else None)
    )

    try:
        # 阶段 1：准备或提取 16kHz 单声道音轨
        token.check_cancelled()
        if should_extract and active_work_dir is not None:
            # 开始新一轮提取前清空旧临时文件，避免残留产物干扰本次执行
            if active_work_dir.exists():
                shutil.rmtree(active_work_dir)
            active_work_dir.mkdir(parents=True, exist_ok=True)

            report("extracting", 10, "正在提取音轨")

            def _on_extract_progress(ratio: float) -> None:
                mapped = 10 + round(min(max(ratio, 0.0), 1.0) * 25)
                if mapped > last_progress:
                    report("extracting", mapped, "正在提取音轨")

            extractor = audio_extractor or extract_audio_track
            audio_input = extractor(
                Path(task.source_path),
                active_work_dir / "audio.wav",
                track_index=task.audio_track_index,
                cancel_token=token,
                on_progress=_on_extract_progress,
            )
        else:
            report("extracting", 15, "正在准备音频输入")
            audio_input = Path(task.source_path)

        # 阶段 2：执行语音识别并统一进行长句切分
        token.check_cancelled()
        transcribe_stage_message = "正在识别意大利语语音"
        report("transcribing", 45, transcribe_stage_message)

        def _on_transcribe_stage(message: str) -> None:
            nonlocal transcribe_stage_message
            transcribe_stage_message = message
            report("transcribing", last_progress, message)

        def _on_transcribe_progress(ratio: float) -> None:
            mapped = 45 + round(min(max(ratio, 0.0), 1.0) * 30)
            if mapped > last_progress:
                report("transcribing", mapped, transcribe_stage_message)

        # 仅向下传递当前 Provider 支持的可选参数，保持与轻量替身及既有子类的兼容性
        transcribe_params = inspect.signature(provider.transcribe).parameters
        transcribe_kwargs: dict[str, Any] = {}
        if "cancel_token" in transcribe_params:
            transcribe_kwargs["cancel_token"] = token
        if "work_dir" in transcribe_params and active_work_dir is not None:
            transcribe_kwargs["work_dir"] = active_work_dir
        if "on_progress" in transcribe_params:
            transcribe_kwargs["on_progress"] = _on_transcribe_progress
        if "on_stage" in transcribe_params:
            transcribe_kwargs["on_stage"] = _on_transcribe_stage

        raw_segments = provider.transcribe(audio_input, language="it", **transcribe_kwargs)
        segments = split_long_segments(raw_segments)
        logger.info("Transcribed %d segments for task_id=%s", len(segments), task.task_id)

        # 阶段 3：落盘 Transcript 并在成功写入后自动清理大体积临时音频
        token.check_cancelled()
        report("transcribing", 80, "正在保存原始转录分句")
        active_sink.save_transcript(task.task_id, segments)

        if active_work_dir is not None and active_work_dir.exists():
            shutil.rmtree(active_work_dir, ignore_errors=True)

        # 阶段 4（可选）：仅传入 translator 时执行翻译与导出，保持 HTTP 回调零回归
        completed_output: str | None = None
        if translator is not None:
            token.check_cancelled()
            report("translating", 82, f"正在翻译中文字幕（0/{len(segments)}）")
            save_translations_fn = getattr(active_sink, "save_translations", None)

            def _on_batch_translated(batch_map: dict[int, str], done: int, total: int) -> None:
                if callable(save_translations_fn):
                    save_translations_fn(task.task_id, batch_map)
                ratio = done / total if total > 0 else 1.0
                mapped = 82 + round(ratio * 13)
                report("translating", mapped, f"正在翻译中文字幕（{done}/{total}）")

            translated_segments = translate_segments(
                segments,
                translator,
                movie_context=movie_context,
                batch_size=batch_size,
                cancel_token=token,
                on_batch_translated=_on_batch_translated,
            )

            if output_path is not None:
                token.check_cancelled()
                report("translating", 98, "正在导出纯中文 SRT 字幕")
                exported_path = export_chinese_srt(translated_segments, output_path)
                completed_output = str(exported_path)

        token.check_cancelled()
        report("completed", 100, "任务已完成", output_path=completed_output)
    except TaskCancelledError:
        logger.info("Subtitle pipeline cancelled for task_id=%s", task.task_id)
        try:
            active_sink.report_progress(
                TaskProgressPayload(
                    task_id=task.task_id,
                    status="cancelled",
                    progress=last_progress,
                    stage_message="用户手动取消任务",
                )
            )
        except Exception:
            logger.exception("Failed to report cancelled status for task_id=%s", task.task_id)
    except Exception as exc:
        logger.exception("Subtitle pipeline failed for task_id=%s", task.task_id)
        error_message = str(exc) or exc.__class__.__name__
        try:
            active_sink.report_progress(
                TaskProgressPayload(
                    task_id=task.task_id,
                    status="failed",
                    progress=last_progress,
                    stage_message="任务执行失败",
                    error_message=error_message,
                )
            )
        except Exception:
            logger.exception("Failed to report failure status for task_id=%s", task.task_id)
    finally:
        registry.unregister(task.task_id, token=token)


def run_translation_pipeline(
    task_id: str,
    segments: list[SubtitleSegment],
    *,
    sink: PipelineSink,
    output_path: Path,
    translator: SubtitleTranslator | None = None,
    movie_context: MovieContext | None = None,
    cancel_token: TaskCancellationToken | None = None,
    cancellation_registry: TaskCancellationRegistry | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> None:
    """复用已有 Transcript 仅执行待译分句翻译与纯中文 .srt 导出，不触碰音轨与 ASR。"""
    registry = (
        cancellation_registry if cancellation_registry is not None else task_cancellation_registry
    )
    token = cancel_token if cancel_token is not None else registry.register(task_id)

    total = len(segments)
    translated_initial = sum(
        1 for seg in segments if seg.translated_text and seg.translated_text.strip()
    )
    last_progress = round((translated_initial / total) * 95) if total > 0 else 95

    def report(
        status: TaskStatus,
        progress: int,
        stage_message: str | None = None,
        exported_output: str | None = None,
        error_message: str | None = None,
    ) -> None:
        nonlocal last_progress
        last_progress = progress
        sink.report_progress(
            TaskProgressPayload(
                task_id=task_id,
                status=status,
                progress=progress,
                stage_message=stage_message,
                output_path=exported_output,
                error_message=error_message,
            )
        )

    try:
        token.check_cancelled()
        # 若仍存在未译分句则按批次补翻并实时落盘；全量已译时直接跳过翻译步骤
        if translated_initial < total:
            if translator is None:
                raise ValueError("存在未翻译分句，必须提供翻译器")

            report(
                "translating", last_progress, f"正在翻译中文字幕（{translated_initial}/{total}）"
            )
            save_translations_fn = getattr(sink, "save_translations", None)

            def _on_batch_translated(batch_map: dict[int, str], done: int, count: int) -> None:
                if callable(save_translations_fn):
                    save_translations_fn(task_id, batch_map)
                mapped = round((done / count) * 95) if count > 0 else 95
                report("translating", mapped, f"正在翻译中文字幕（{done}/{count}）")

            translated_segments = translate_segments(
                segments,
                translator,
                movie_context=movie_context,
                batch_size=batch_size,
                cancel_token=token,
                on_batch_translated=_on_batch_translated,
            )
        else:
            translated_segments = list(segments)

        token.check_cancelled()
        report("translating", 98, "正在导出纯中文 SRT 字幕")
        exported_path = export_chinese_srt(translated_segments, output_path)

        token.check_cancelled()
        report("completed", 100, "任务已完成", exported_output=str(exported_path))
    except TaskCancelledError:
        logger.info("Translation pipeline cancelled for task_id=%s", task_id)
        try:
            sink.report_progress(
                TaskProgressPayload(
                    task_id=task_id,
                    status="cancelled",
                    progress=last_progress,
                    stage_message="用户手动取消任务",
                )
            )
        except Exception:
            logger.exception("Failed to report cancelled status for task_id=%s", task_id)
    except Exception as exc:
        logger.exception("Translation pipeline failed for task_id=%s", task_id)
        error_message = str(exc) or exc.__class__.__name__
        try:
            sink.report_progress(
                TaskProgressPayload(
                    task_id=task_id,
                    status="failed",
                    progress=last_progress,
                    stage_message="任务执行失败",
                    error_message=error_message,
                )
            )
        except Exception:
            logger.exception("Failed to report failure status for task_id=%s", task_id)
    finally:
        registry.unregister(task_id, token=token)
