import logging
from pathlib import Path

from app.asr.base import ASRProvider
from app.asr.factory import create_asr_provider
from app.pipeline.callback import ServerCallbackClient
from app.pipeline.cancellation import (
    TaskCancellationRegistry,
    TaskCancellationToken,
    TaskCancelledError,
    task_cancellation_registry,
)
from app.pipeline.sink import PipelineSink
from app.schemas import CreateTaskRequest, TaskProgressPayload, TaskStatus

logger = logging.getLogger(__name__)


def run_subtitle_pipeline(
    task: CreateTaskRequest,
    asr_provider: ASRProvider | None = None,
    sink: PipelineSink | None = None,
    cancel_token: TaskCancellationToken | None = None,
    cancellation_registry: TaskCancellationRegistry | None = None,
) -> None:
    """
    电影语音 -> 中文字幕主流程（后续按阶段逐步填入）：
    1. audio.py: ffmpeg 提取 16kHz 音轨
    2. asr/: 意大利语语音识别（mock / cloud / local）
    3. translator.py: 滑动窗口上下文 LLM 翻译（意 -> 中）
    4. subtitle.py: 断行优化、导出 SRT 并输出终态

    执行字幕生成流水线并通过 PipelineSink 上报进度与原始转录分句。
    当前阶段打通 mock ASR 与分句落盘闭环，后续切片将逐步接入真实音频提取与翻译。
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

    try:
        # 阶段 1：准备音轨输入并上报进入识别阶段
        token.check_cancelled()
        report("extracting", 15, "正在准备音频输入")

        token.check_cancelled()
        report("transcribing", 45, "正在识别意大利语语音")

        # 阶段 2：执行语音识别并持久化原始转录分句
        segments = provider.transcribe(Path(task.source_path), language="it")
        logger.info("Transcribed %d segments for task_id=%s", len(segments), task.task_id)

        token.check_cancelled()
        report("transcribing", 80, "正在保存原始转录分句")
        active_sink.save_transcript(task.task_id, segments)

        # 阶段 3：当前 Tracer Bullet 闭环完成后上报终态以释放服务端互斥锁
        token.check_cancelled()
        report("completed", 100, "任务已完成")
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
