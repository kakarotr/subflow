# 04: 断点续翻（resume）与修改 Movie Context 覆盖重译（retranslate）

**What to build:** 完整兑现本地持久化 `Transcript` 的复用价值，让翻译中途失败或调整专有名词词表后无需重跑耗时的语音识别。实现 `subflow resume <target>`，自动识别 `<target>` 为原电影文件路径或本地状态 JSON 文件路径，仅对 `translated_text` 为空的剩余 `Subtitle Segment` 按批次补翻（沿用前序已译片段作为滑动上下文），绝不重跑语音识别或已翻批次，并在全部补翻完成后导出纯中文 `.srt`；若检测到所有分句其实已有译文，则跳过 LLM 调用直接完成 `.srt` 导出。实现 `subflow retranslate <target>`，支持传入新的 `--context`/`--title` 更新并写回本地状态 JSON，或不传新上下文直接沿用原有 `Movie Context`，清空旧译文并复用已有 `Transcript` 全量重译与导出 `.srt`。两个命令全程遵守 `.srt` 前置 Fail-fast 覆盖保护、`--force`、`-o/--output`、`Ctrl+C` 中断保留已译批次，且通过状态文件定位时不强校验原视频文件仍在原路径。

**Blocked by:** 03: Movie Context 解析、上下文感知分批意→中翻译、断行与纯中文 .srt 导出

**Status:** done

- [x] `subflow resume <target>` 与 `subflow retranslate <target>` 均支持通过原视频路径（自动匹配对应状态目录）或直接传入状态 JSON 文件路径定位任务；通过状态文件路径定位时，即使原视频已被移动或删除仍可正常完成翻译与导出
- [x] `subflow resume` 仅补翻尚未有中文译文的剩余 `Subtitle Segment`（同时沿用紧邻的前序已译分句作为滑动上下文），绝不触发 ASR 或重复请求已翻批次；若所有分句均已存在译文，直接跳过 LLM 调用完成纯中文 `.srt` 导出
- [x] `subflow retranslate` 支持传入 `--context`/`--title` 更新本地状态中的 `Movie Context` 并清空覆盖全量重译；未传 `--context`/`--title` 时沿用已有 `Movie Context` 全量重译（全程不重跑 ASR）
- [x] `resume` 与 `retranslate` 在发起任何 LLM 请求前均执行目标 `.srt` 覆盖前置校验（已存在且未传 `--force` 时快速报错退出，支持 `-o/--output` 输出到新路径），运行中按 `Ctrl+C` 安全中止并返回退出码 `130` 同时保留已落盘译文批次
- [x] 面对不存在的任务状态或尚未产出 `Transcript` 的状态文件，返回清晰中文错误提示与非零退出码
- [x] `CliRunner` 顶层集成测试覆盖视频路径与状态文件双定位、原视频缺失容错、续翻跳过已译批次与全量已译直接补导、重译更新/沿用上下文覆盖重译、以及前置覆盖保护与中断恢复，且既有测试与 `ruff` 检查全部通过

## Comments

- 2026-12-20：按 TDD 垂直切片完成 Ticket #4。在 `app/cli/state.py` 新增 `TaskStateError` 与 `resolve_target_task_state` 支持原视频路径与状态 JSON 路径双定位（状态 JSON 路径定位时不校验原视频存在性），并统一拦截不存在、损坏或缺少 `Transcript`（`segments` 为空）的状态；在 `app/pipeline/runner.py` 新增 `run_translation_pipeline`（保持 `run_subtitle_pipeline` 与 FastAPI 回调零改动），复用 `translate_segments` 与 `export_chinese_srt`，支持全量已译直接跳过翻译导出 `.srt`、逐批落盘与取消/失败保留已译批次；在 `app/cli/main.py` 新增 `_resolve_output_path`、`_ensure_output_writable`、`_finalize_cli_task`、`_merge_retranslate_context` 及 `resume`/`retranslate` 子命令（`resume` 全量已译时不初始化翻译器，`retranslate` 全部前置校验通过后再更新上下文与清空旧译文并落盘，仅传 `--title` 时保留既有 `synopsis` 与 `glossary`）；在 `tests/test_cli.py` 新增 8 条顶层 `CliRunner` 集成测试覆盖全部验收场景。验证结果：`uv run --directory apps/worker ruff check .`、`ruff format --check .`（40 files already formatted）与 `pytest`（92 passed）全部通过。
