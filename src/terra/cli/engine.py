"""Launch the importer (terra.main) as a child process, one region per run."""
import os
import shlex
import signal
import subprocess
import sys


def engine_command() -> list[str]:
    override = os.environ.get("TERRA_ENGINE")  # test/dev seam
    return shlex.split(override) if override else [sys.executable, "-m", "terra.main"]


def run_engine(args: list[str]) -> int:
    """Run attached to the terminal and return its exit code.

    The engine installs its own SIGINT handler, so the parent ignores Ctrl+C
    while it runs and lets the engine clean up. (A no-op handler, not SIG_IGN,
    so the child does not inherit an ignored signal.)
    """
    previous = signal.signal(signal.SIGINT, lambda *_: None)
    try:
        return subprocess.call([*engine_command(), *args])
    except OSError as exc:
        print(f"No se pudo ejecutar el motor: {exc}", file=sys.stderr)
        return 127
    finally:
        signal.signal(signal.SIGINT, previous)


def load_catalog() -> list[dict]:
    from terra.aws.resources import service_catalog
    return service_catalog()
