"""Find runs that stopped before finishing, so the wizard can offer to resume them.

Reads the workspace's terra.json directly: no engine import, no AWS calls.
"""
import json
from pathlib import Path

STAGE_NAMES = {
    0: "sin etapas completadas",
    1: "inicialización de Terraform",
    2: "listas base",
    3: "obtención de recursos",
    4: "dependencias conocidas",
    5: "dependencias detectadas",
    6: "pasadas de dependencias",
    7: "plan previo a importar",
    8: "validación final",
    9: "importación",
    10: "verificación final",
}


def read_manifest(workspace: Path) -> dict | None:
    try:
        with open(Path(workspace) / "terra.json", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def pending_run(workspace: Path) -> dict | None:
    """The manifest of an unfinished run in `workspace`, or None if there is nothing to resume."""
    data = read_manifest(workspace)
    if not data or data.get("status") == "completed":
        return None
    return data


def describe(data: dict) -> str:
    last = int(data.get("last_completed_stage") or 0)
    name = STAGE_NAMES.get(last, f"etapa {last}")
    kinds = (data.get("command") or {}).get("type") or "all"
    return f"-t {kinds} · se quedó tras la etapa {last}/10 ({name})"


def resume_args(region: str) -> list[str]:
    # Types and flags come back from terra.json; the profile from AWS_PROFILE, as in a new run.
    return ["--resume", "-r", region]
