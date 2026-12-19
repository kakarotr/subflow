import shutil
from pathlib import Path
from typing import Annotated, Literal

import typer
from rich.console import Console
from rich.table import Table

from app.asr.base import ASRProvider
from app.asr.factory import create_asr_provider
from app.cli.context import MovieContextError, load_movie_context
from app.cli.sink import (
    SIGINT_EXIT_CODE,
    STAGE_LABELS,
    CliPipelineSink,
    sigint_cancellation,
)
from app.cli.state import (
    get_cli_tasks_dir,
    list_task_states,
    load_task_state,
    resolve_task_paths,
)
from app.config import settings
from app.pipeline.audio import (
    AudioExtractor,
    FfprobeRunner,
    MediaProbeError,
    extract_audio_track,
    probe_audio_tracks,
    run_ffprobe,
)
from app.pipeline.cancellation import TaskCancellationToken
from app.pipeline.runner import run_subtitle_pipeline
from app.pipeline.translator import OpenAISubtitleTranslator, SubtitleTranslator
from app.schemas import AudioTrack, CliTaskState, CreateTaskRequest

app = typer.Typer(
    help="SubFlow 本地意大利语电影中文字幕命令行工具",
    no_args_is_help=True,
)


def get_ffprobe_runner() -> FfprobeRunner:
    """返回默认 ffprobe 执行器，供测试在最外边界替换。"""
    return run_ffprobe


def get_audio_extractor() -> AudioExtractor:
    """返回默认 ffmpeg 音轨提取器，供测试在最外边界替换。"""
    return extract_audio_track


def get_asr_provider(provider_name: str | None = None) -> ASRProvider:
    """按配置或命令行参数创建 ASRProvider，供测试替换。"""
    return create_asr_provider(provider_name)


def get_translator() -> SubtitleTranslator:
    """按默认 LLM 配置创建意→中分批翻译器，供测试在最外边界替换。"""
    return OpenAISubtitleTranslator()


def get_tasks_base_dir() -> Path:
    """返回 CLI 任务状态根目录，供测试隔离到 tmp_path。"""
    return get_cli_tasks_dir()


def get_console(*, stderr: bool = False) -> Console:
    """按当前标准输出流创建 Console，确保 CliRunner 能捕获输出。"""
    return Console(stderr=stderr)


@app.command()
def probe(video: Annotated[Path, typer.Argument(help="本地电影文件路径")]) -> None:
    """探测电影容器中的所有 Audio Track 并高亮推荐的意大利语音轨"""
    source_path = video.expanduser().resolve()
    console = get_console()
    err_console = get_console(stderr=True)

    # 调用音频探测并统一处理探测异常，返回非零退出码
    try:
        result = probe_audio_tracks(source_path, runner=get_ffprobe_runner())
    except MediaProbeError as exc:
        err_console.print(f"[red]探测失败: {exc}[/red]")
        raise typer.Exit(code=1) from exc

    if not result.tracks:
        console.print(f"[yellow]未在文件中检测到任何音轨: {source_path}[/yellow]")
        return

    # 使用 Rich Table 渲染音轨元数据并高亮推荐轨道
    table = Table(title=f"Audio Tracks - {source_path.name}")
    table.add_column("Index", justify="right")
    table.add_column("Codec")
    table.add_column("Language")
    table.add_column("Title")
    table.add_column("Channels", justify="right")
    table.add_column("Default", justify="center")
    table.add_column("推荐", justify="center")

    for track in result.tracks:
        is_recommended = track.index == result.recommended_track_index
        table.add_row(
            str(track.index),
            track.codec,
            track.language or "-",
            track.title or "-",
            str(track.channels) if track.channels is not None else "-",
            "是" if track.is_default else "-",
            "★ 推荐" if is_recommended else "",
            style="bold green" if is_recommended else None,
        )

    console.print(table)
    if result.recommended_track_index is not None:
        console.print(f"推荐音轨索引：[bold green]{result.recommended_track_index}[/bold green]")


@app.command("list")
def list_tasks() -> None:
    """列出本地已保存的任务状态"""
    console = get_console()
    records = list_task_states(base_dir=get_tasks_base_dir())

    if not records:
        console.print("[yellow]本地暂无已保存的任务状态。[/yellow]")
        return

    table = Table(title="SubFlow 本地任务列表")
    table.add_column("片名")
    table.add_column("源文件", overflow="fold")
    table.add_column("当前阶段")
    table.add_column("翻译进度", justify="right")
    table.add_column("状态文件", overflow="fold")

    for record in records:
        state = record.state
        stage_label = STAGE_LABELS.get(state.status, state.status)
        translated = sum(
            1 for seg in state.segments if seg.translated_text and seg.translated_text.strip()
        )
        total = len(state.segments)

        table.add_row(
            state.title,
            state.source_path,
            f"{stage_label} ({state.progress}%)",
            f"{translated}/{total}",
            str(record.state_path),
        )

    console.print(table)


@app.command()
def run(
    video: Annotated[Path, typer.Argument(help="本地电影文件路径")],
    track: Annotated[
        int | None, typer.Option("--track", help="显式指定 Audio Track 流索引")
    ] = None,
    provider: Annotated[
        Literal["mock", "cloud", "local"] | None,
        typer.Option("--provider", help="临时覆盖默认的 ASR 引擎"),
    ] = None,
    vocal_separation: Annotated[
        bool | None,
        typer.Option("--vocal-separation/--no-vocal-separation", help="临时覆盖默认人声分离开关"),
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option("-o", "--output", help="自定义输出字幕路径"),
    ] = None,
    context: Annotated[
        Path | None,
        typer.Option("--context", help="影片上下文文件路径（支持 .json / .txt / .md）"),
    ] = None,
    title: Annotated[
        str | None,
        typer.Option("--title", help="显式指定或覆盖影片片名"),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="允许覆盖已有目标字幕或本地 Transcript"),
    ] = False,
) -> None:
    """针对本地电影执行音轨提取、语音识别、意→中分批翻译并导出纯中文 .srt 字幕"""
    source_path = video.expanduser().resolve()
    console = get_console()
    err_console = get_console(stderr=True)

    # 1. Fail-fast：先校验源文件、本地已有 Transcript 保护、目标字幕路径与影片上下文
    if not source_path.exists():
        err_console.print(f"[red]视频文件不存在：{source_path}[/red]")
        raise typer.Exit(code=1)

    if not source_path.is_file():
        err_console.print(f"[red]指定路径不是有效文件：{source_path}[/red]")
        raise typer.Exit(code=1)

    paths = resolve_task_paths(source_path, base_dir=get_tasks_base_dir())
    existing_state = load_task_state(paths.state_path)
    if existing_state is not None and existing_state.segments and not force:
        err_console.print(
            "[red]本地已存在该影片的 Transcript 状态，默认拒绝覆盖："
            f"{paths.state_path}[/red]\n"
            "[yellow]提示：请改用 subflow resume / subflow retranslate，"
            "或传入 --force 重跑识别。[/yellow]"
        )
        raise typer.Exit(code=1)

    output_path = (
        output.expanduser().resolve()
        if output is not None
        else source_path.with_name(f"{source_path.stem}.zh.srt")
    )
    if output_path.exists() and not force:
        err_console.print(f"[red]目标字幕已存在：{output_path}（如需覆盖请显式传入 --force）[/red]")
        raise typer.Exit(code=1)

    try:
        movie_context = load_movie_context(context, title=title)
    except MovieContextError as exc:
        err_console.print(f"[red]上下文加载失败：{exc}[/red]")
        raise typer.Exit(code=1) from exc

    # 2. 解析有效配置，初始化 ASR 引擎与 LLM 翻译器；非 local 模式自动跳过人声分离
    active_provider = provider or settings.asr_provider
    enable_vs = settings.enable_vocal_separation if vocal_separation is None else vocal_separation
    if active_provider != "local" and enable_vs:
        console.print(f"[yellow]当前为 {active_provider} 模式, 已自动跳过人声分离[/yellow]")

    try:
        asr_provider = get_asr_provider(active_provider)
    except (NotImplementedError, ValueError) as exc:
        err_console.print(f"[red]初始化 ASR 引擎失败: {exc}[/red]")
        raise typer.Exit(code=1) from exc

    try:
        translator = get_translator()
    except ValueError as exc:
        err_console.print(f"[red]初始化翻译模型失败: {exc}[/red]")
        raise typer.Exit(code=1) from exc

    # 3. 探测音轨并确定目标 Audio Track
    try:
        probe_result = probe_audio_tracks(source_path, runner=get_ffprobe_runner())
    except MediaProbeError as exc:
        err_console.print(f"[red]音轨探测失败：{exc}[/red]")
        raise typer.Exit(code=1) from exc

    selected_track: AudioTrack | None
    if track is not None:
        selected_track = next((t for t in probe_result.tracks if t.index == track), None)
        if selected_track is None:
            err_console.print(f"[red]未在影片中找到索引为 {track} 的音轨。[/red]")
            raise typer.Exit(code=1)
    else:
        recommended_idx = probe_result.recommended_track_index
        selected_track = (
            next((t for t in probe_result.tracks if t.index == recommended_idx), None)
            if recommended_idx is not None
            else None
        )
        if selected_track is None:
            err_console.print(f"[red]未在影片中检测到可用音轨：{source_path}[/red]")
            raise typer.Exit(code=1)

    # 4. 初始化状态、绑定 SIGINT 取消令牌并执行核心流水线
    if force and paths.tmp_dir.exists():
        shutil.rmtree(paths.tmp_dir, ignore_errors=True)

    task_id = paths.task_dir.name
    effective_title = (
        movie_context.title
        if movie_context is not None and movie_context.title
        else source_path.stem
    )
    state = CliTaskState(
        task_id=task_id,
        title=effective_title,
        source_path=str(source_path),
        output_path=str(output_path),
        audio_track=selected_track,
        movie_context=movie_context,
    )
    request = CreateTaskRequest(
        task_id=task_id,
        source_path=str(source_path),
        audio_track_index=selected_track.index,
    )
    token = TaskCancellationToken(task_id)
    audio_extractor = get_audio_extractor() if asr_provider.requires_audio_extraction else None

    try:
        with (
            CliPipelineSink(paths.state_path, state, console=console) as sink,
            sigint_cancellation(token, console=console),
        ):
            run_subtitle_pipeline(
                task=request,
                asr_provider=asr_provider,
                sink=sink,
                cancel_token=token,
                work_dir=paths.tmp_dir,
                audio_extractor=audio_extractor,
                translator=translator,
                movie_context=movie_context,
                output_path=output_path,
            )
    except KeyboardInterrupt as exc:
        err_console.print("[yellow]任务已强制中断。[/yellow]")
        raise typer.Exit(code=SIGINT_EXIT_CODE) from exc

    # 5. 根据流水线落盘的终态映射进程退出码
    if state.status == "cancelled":
        err_console.print("[yellow]任务已取消。[/yellow]")
        raise typer.Exit(code=SIGINT_EXIT_CODE)

    if state.status == "failed":
        detail = state.error_message or "未知错误"
        err_console.print(f"[red]任务执行失败：{detail}[/red]")
        raise typer.Exit(code=1)

    console.print(
        f"[green]任务完成[/green]，已导出纯中文字幕至：{output_path}（状态文件：{paths.state_path}）"
    )
