from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.pipeline.audio import (
    FfprobeNotFoundError,
    FfprobeRunner,
    FfprobeTimeoutError,
    MediaFileNotFoundError,
    MediaProbeError,
    probe_audio_tracks,
    run_ffprobe,
)
from app.schemas import MediaProbeResponse, ProbeMediaRequest

router = APIRouter(prefix="/media", tags=["media"])


def get_ffprobe_runner() -> FfprobeRunner:
    """提供执行 ffprobe 的默认函数，供测试通过 dependency_overrides 替身。"""
    return run_ffprobe


@router.post("/probe", response_model=MediaProbeResponse)
def probe_media(
    payload: ProbeMediaRequest,
    *,
    runner: Annotated[FfprobeRunner, Depends(get_ffprobe_runner)],
) -> MediaProbeResponse:
    """探测本地视频文件的全部 Audio Track 并计算推荐默认音轨。"""
    source_path = payload.source_path.strip()
    if not source_path:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的文件路径")

    try:
        return probe_audio_tracks(Path(source_path), runner=runner)
    except MediaFileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except FfprobeNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except FfprobeTimeoutError as exc:
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)) from exc
    except MediaProbeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
