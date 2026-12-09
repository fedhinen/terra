"""Terminal look: cyan labels, a talking face, gradient spinner, ✔ ▲ ✖ lines."""
import os
import sys
import time
from contextlib import contextmanager

import questionary
from prompt_toolkit.styles import Style
from rich.console import Console
from rich.live import Live
from rich.text import Text

console = Console(highlight=False)

CYAN = "#00d7ff"
GRADIENT = ["#883AE3", "#6B22EF", "#5711F8", "#3640FC", "#2387F1", "#3DA9A3", "#47DA93"]

STYLE = Style([
    ("qmark", f"fg:#000000 bg:{CYAN} bold"),
    ("question", "bold"),
    ("pointer", f"fg:{CYAN} bold"),
    ("highlighted", f"fg:{CYAN} bold"),
    ("selected", "fg:#5fd75f"),
    ("answer", f"fg:{CYAN}"),
    ("instruction", "fg:#808080"),
    ("separator", "fg:#808080"),
    ("text", ""),
])


def label(text: str) -> str:
    """Markup for a cyan tag such as ' regiones '."""
    return f"[black on {CYAN}] {text} [/]"


def ok(text: str) -> None:
    console.print(f"     [green]✔[/]  {text}")


def warn(text: str) -> None:
    console.print(f"     [yellow]▲[/]  {text}")


def fail(text: str) -> None:
    console.print(f"     [red]✖[/]  {text}")


def dim(text: str) -> str:
    return f"[dim]{text}[/]"


def say(*messages: str, name: str = "terra") -> None:
    """Print messages inside a small face, typing them word by word on a TTY."""
    eyes, mouth = "◠", "◡"
    for message in messages:
        words = message.split()

        def face(shown: str, eye: str = "●", m: str = "•") -> Text:
            return Text.from_markup(
                f"\n╭─────╮  [bold cyan]{name}:[/]\n│ {eye} [bright_cyan]{m}[/] {eye}  {shown}\n╰─────╯"
            )

        if not console.is_terminal:
            console.print(face(message, eyes, mouth))
            continue
        with Live(face(""), console=console, refresh_per_second=30, transient=False) as live:
            for i in range(1, len(words) + 1):
                live.update(face(" ".join(words[:i])))
                time.sleep(0.07)
            live.update(face(message, eyes, mouth))
        time.sleep(0.5)


@contextmanager
def working(text: str, done: str | None = None):
    """Spinner while a block runs, then a ✔ line (skipped when `done` is None)."""
    console.print()
    if not console.is_terminal:
        yield
        if done:
            console.print(f"     ✔  {done}")
        return
    with console.status(f"{text}", spinner="dots12", spinner_style=GRADIENT[3]):
        yield
    if done:
        console.print(f"     [green]✔  {done}[/]")


def ask(question: questionary.Question):
    """Run a questionary prompt; Ctrl+C exits cleanly instead of returning None."""
    console.print()  # breathing room between questions
    answer = question.ask()
    if answer is None:
        console.print(f"\n {label('cancelado')}  No se ejecutó nada.\n")
        sys.exit(0)
    return answer


def is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
