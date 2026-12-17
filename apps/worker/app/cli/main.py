import typer

app = typer.Typer(
    help="SubFlow 本地意大利语电影中文字幕命令行工具",
    no_args_is_help=True,
)


@app.callback()
def main():
    print("sss")
