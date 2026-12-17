from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Path, status

from app.asr.base import ASRProvider
from app.asr.factory import create_asr_provider
from app.pipeline.callback import ServerCallbackClient
from app.pipeline.cancellation import (
    TaskCancellationRegistry,
    task_cancellation_registry,
)
from app.pipeline.runner import run_subtitle_pipeline
from app.pipeline.sink import PipelineSink
from app.schemas import CreateTaskRequest

router = APIRouter(prefix="/tasks", tags=["tasks"])


def get_asr_provider() -> ASRProvider:
    """解析用于执行任务的当前 ASR 提供方。"""
    return create_asr_provider()


def get_pipeline_sink() -> PipelineSink:
    """解析用于向服务端回传进度与分句的流水线输出接收器。"""
    return ServerCallbackClient()


def get_cancellation_registry() -> TaskCancellationRegistry:
    """解析用于管理运行中任务取消信号的注册表。"""
    return task_cancellation_registry


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def create_task(
    payload: CreateTaskRequest,
    *,
    background_tasks: BackgroundTasks,
    asr_provider: Annotated[ASRProvider, Depends(get_asr_provider)],
    pipeline_sink: Annotated[PipelineSink, Depends(get_pipeline_sink)],
    cancellation_registry: Annotated[TaskCancellationRegistry, Depends(get_cancellation_registry)],
) -> dict[str, object]:
    """接收字幕生成任务并将后台处理流水线加入队列。"""
    # 使用注入的 ASR 提供方与输出接收器在后台调度执行字幕流水线
    cancel_token = cancellation_registry.register(payload.task_id)
    background_tasks.add_task(
        run_subtitle_pipeline,
        payload,
        asr_provider,
        pipeline_sink,
        cancel_token,
        cancellation_registry,
    )
    return {
        "accepted": True,
        "taskId": payload.task_id,
    }


@router.post("/{task_id}/cancel")
def cancel(
    task_id: str = Path(),
    *,
    registry: Annotated[TaskCancellationRegistry, Depends(get_cancellation_registry)],
) -> dict[str, object]:
    """向运行中的指定任务发送取消信号。"""
    cancelled = registry.cancel(task_id)
    return {
        "taskId": task_id,
        "cancelled": cancelled,
    }
