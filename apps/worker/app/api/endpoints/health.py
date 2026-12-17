import platform
import shutil

from fastapi import APIRouter

from app.config import settings

router = APIRouter(tags=["health"])


def _detect_cuda() -> bool:
    try:
        import torch  # type: ignore[import-not-found]

        return bool(torch.cuda.is_available())
    except ImportError:
        return False


@router.get("/health")
def health() -> dict[str, object]:
    return {
        "status": "ok",
        "asrProvider": settings.asr_provider,
        "asrModel": settings.asr_model,
        "ffmpegAvailable": shutil.which("ffmpeg") is not None,
        "cudaAvailable": _detect_cuda(),
        "python": platform.python_version(),
        "dataDir": str(settings.resolved_data_dir),
    }
