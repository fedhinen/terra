"""Guided flow shown by `terra` with no arguments."""
import getpass
import os
import subprocess
import sys
from pathlib import Path

import questionary
from questionary import Choice
from rich.markup import escape

from terra.cli import ui
from terra.cli.checks import check_all
from terra.cli.engine import load_catalog, run_engine
from terra.cli.options import TOGGLES, VALUE_OPTIONS, build_args, format_command
from terra.cli.resume import describe, pending_run, resume_args
from terra.cli.services import group_catalog, resolve_tokens
from terra.cli.session import (
    HINTS, credential_source, default_region, get_identity, list_enabled_regions, list_profiles, use_profile,
)
from terra.cli.ui import ask, console, dim, fail, label, ok, warn, working

MARK_HELP = "(espacio marca, a todos, Enter confirma)"


def _select(tag, message, choices, default=None):
    return ask(questionary.select(message, choices=choices, default=default, qmark=f" {tag} ", pointer="▶", style=ui.STYLE))


def _checkbox(tag, message, choices, minimum_message="Marca al menos una opción"):
    return ask(questionary.checkbox(
        message, choices=choices, qmark=f" {tag} ", pointer="▶", style=ui.STYLE, instruction=MARK_HELP,
        use_jk_keys=False, validate=lambda picked: bool(picked) or minimum_message,
    ))


def _text(tag, message, default="", validate=None):
    return ask(questionary.text(message, default=default, qmark=f" {tag} ", style=ui.STYLE, validate=validate))


def _confirm(tag, message, default=True):
    return ask(questionary.confirm(message, default=default, qmark=f" {tag} ", style=ui.STYLE))


def _first_name() -> str:
    try:
        out = subprocess.run(["git", "config", "user.name"], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    return (out or getpass.getuser()).split()[0]


# 1. Dependencies ------------------------------------------------------------
def step_dependencies() -> list[dict]:
    with working("Revisando dependencias", "Dependencias revisadas"):
        results = check_all()
        catalog = None
        catalog_error = ""
        try:
            catalog = load_catalog()
        except Exception as exc:
            catalog_error = f"{type(exc).__name__}: {exc}"

    blocked, hints = False, []
    for r in results:
        req, name = r.req, f"{r.req.label} {r.version or ''}".strip()
        if r.status == "ok":
            ok(name)
        elif r.status == "outdated":
            warn(f"{name} {dim(f'(recomendado ≥ {req.recommended})')}")
        elif r.status == "unknown":
            warn(f"{req.label} {dim('(no se pudo leer la versión)')}")
        elif r.blocking:
            blocked = True
            fail(f"{req.label} no está instalado" if r.status == "missing"
                 else f"{name} es muy antiguo {dim(f'(mínimo {req.minimum})')}")
            hints.append(f"{req.label}: {req.install}")
        else:
            state = "no encontrado" if r.status == "missing" else f"{r.version} es antiguo"
            warn(f"{req.label} {state} {dim(f'({req.note})')}")

    if catalog is None:
        blocked = True
        fail("El motor de terra no arrancó")
        console.print(dim(escape(f"        {catalog_error}")))
    else:
        ok(f"Motor de terra {dim(f'({len(catalog)} servicios)')}")

    if blocked:
        for hint in hints:
            console.print(f"     {hint}")
        console.print(f"\n {label('error')}  Faltan dependencias obligatorias.\n")
        sys.exit(1)
    return catalog


# 2. Session -----------------------------------------------------------------
def step_session():
    while True:
        with working("Validando sesión con sts get-caller-identity"):
            identity = get_identity()
        if identity.ok:
            ok(f"Sesión válida {dim(f'({credential_source()})')}")
            console.print(dim(f"        Cuenta {identity.account}  ·  {identity.arn}"))
            return identity

        fail(HINTS[identity.reason])
        if identity.detail:
            console.print(dim(escape(f"        {identity.detail}")))

        profiles = list_profiles()
        if not profiles:
            console.print(f"\n {label('error')}  No hay una sesión de AWS utilizable.\n")
            sys.exit(1)
        choice = _select("perfil", "¿Quieres usar otro perfil de ~/.aws/config?",
                         [Choice(p, value=p) for p in profiles] + [Choice("Salir (renovaré mis credenciales)", value=None)])
        if choice is None:
            sys.exit(1)
        use_profile(choice)


# 3. Regions -----------------------------------------------------------------
def step_regions() -> list[str]:
    current = default_region()
    with working("Consultando regiones habilitadas", "Regiones consultadas"):
        regions, fallback = list_enabled_regions(current)
    if fallback:
        warn("No pude consultar ec2:DescribeRegions, uso la lista de regiones comunes")
    console.print(dim("     terra importa una región a la vez; con varias, las recorre en orden."))
    return _checkbox("regiones", "¿Qué regiones quieres importar?",
                     [Choice(r, value=r, checked=(r == current)) for r in regions], "Marca al menos una región")


# 4. Services ----------------------------------------------------------------
def step_services(catalog: list[dict]) -> list[str]:
    how = _select("servicios", "¿Qué quieres importar?", [
        Choice("Elegir por categoría  (vpc, ec2, s3, rds...)", value="browse"),
        Choice("Escribir los códigos  (ej. vpc,ec2,s3)", value="type"),
        Choice("Todo lo que haya en la cuenta  (tarda mucho)", value="all"),
    ])
    if how == "all":
        return ["all"]
    return _type_services(catalog) if how == "type" else _browse_services(catalog)


def _type_services(catalog: list[dict]) -> list[str]:
    def validate(text: str):
        codes, unknown = resolve_tokens(text, catalog)
        if unknown:
            return f"No reconozco: {', '.join(unknown)}"
        return bool(codes) or "Escribe al menos un código"

    codes, _ = resolve_tokens(_text("servicios", "Códigos separados por coma", "vpc", validate), catalog)
    return codes


def _browse_services(catalog: list[dict]) -> list[str]:
    groups = group_catalog(catalog)
    names = _checkbox("categorías", "Categorías a explorar",
                      [Choice(f"{name}  · {len(services)} servicios", value=name) for name, services in groups],
                      "Marca al menos una categoría")
    codes: list[str] = []
    for name, services in groups:
        if name not in names:
            continue
        width = max(len(s["code"]) for s in services)
        picked = _checkbox(name.lower(), "Servicios",
                           [Choice(f"{s['code']:<{width}}  {s['description']}", value=s["code"]) for s in services],
                           "Marca al menos un servicio")
        codes += picked
    return codes


# 5. Advanced options --------------------------------------------------------
def step_options(types: list[str]) -> tuple[list[str], dict]:
    if not _confirm("opciones", "¿Configurar opciones avanzadas? (merge, archivo único, exclusiones...)", False):
        return [], {}
    toggles = ask(questionary.checkbox(
        "Activa las que necesites", qmark=" opciones ", pointer="▶", style=ui.STYLE, instruction=MARK_HELP, use_jk_keys=False,
        choices=[Choice(f"{flag:<9} {text}" + (f"  · {hint}" if hint else ""), value=key) for key, flag, text, hint in TOGGLES],
    ))
    available = [o for o in VALUE_OPTIONS if o.applies(types)]
    chosen = ask(questionary.checkbox(
        "Opciones con valor", qmark=" opciones ", pointer="▶", style=ui.STYLE, instruction=MARK_HELP, use_jk_keys=False,
        choices=[Choice(f"{o.flag:<9} {o.label}  · {o.hint}", value=o.key) for o in available],
    ))
    values = {}
    for option in available:
        if option.key in chosen:
            values[option.key] = _text(option.flag, f"{option.label} ({option.hint})", validate=option.validate).strip()
    return toggles, values


# 6. Confirm and run ---------------------------------------------------------
def workspace_path(account: str, region: str) -> Path:
    return Path("generated") / f"tf-{account}-{region}"


RESUME, RESTART, SKIP = "resume", "restart", "skip"


def step_resume(identity, regions) -> dict[str, str]:
    """For each region with an unfinished run, ask whether to resume, restart or skip it."""
    decisions = {}
    for region in regions:
        data = pending_run(workspace_path(identity.account, region))
        if not data:
            continue
        console.print(f"\n {label('pendiente')}  {region}: hay una ejecución sin terminar")
        console.print(dim(f"     {describe(data)}"))
        decisions[region] = _select("retomar", f"¿Qué hago con {region}?", [
            Choice("Retomar donde se quedó", RESUME),
            Choice("Empezar de nuevo (borra el workspace)", RESTART),
            Choice("Omitir esta región", SKIP),
        ], default=RESUME)
    return decisions


def step_run(identity, regions, types, toggles, values, decisions=None) -> int:
    decisions = decisions or {}
    merge = "merge" in toggles
    plans = []
    for region in regions:
        workspace = workspace_path(identity.account, region)
        if decisions.get(region) == RESUME:
            plans.append((region, workspace, resume_args(region), False))
        else:
            plans.append((region, workspace, build_args(types, region, toggles, values), workspace.exists()))

    console.print(f"\n {label('resumen')}  Cuenta {identity.account}")
    for region, workspace, args, exists in plans:
        note = f"  [yellow]▲ {workspace} existe y se reemplazará (activa Merge para conservarlo)[/]" if exists and not merge else ""
        console.print(f"     [cyan]$[/] {escape(format_command(args))}{note}", soft_wrap=True)
    if "all" in types:
        console.print(dim("     Importar todo puede tardar mucho; considera el modo rápido (-f)."))
    console.print(dim(f"     Salida en {Path.cwd() / 'generated'}\n"))

    extra = f" ({len(plans)} regiones, una tras otra)" if len(plans) > 1 else ""
    if not _confirm("listo", f"¿Empezar{extra}?", True):
        console.print(f"\n {label('cancelado')}  No se ejecutó nada.\n")
        return 0

    outcomes = []
    for region, workspace, args, _ in plans:
        console.print(f"\n {label(region)}  {dim(escape(format_command(args)))}\n")
        outcomes.append((region, workspace, run_engine(args)))

    console.print(f"\n {label('fin')}")
    for region, workspace, code in outcomes:
        (ok if code == 0 else fail)(f"{region}  {dim(str(workspace) if code == 0 else f'terminó con código {code}')}")
    console.print()
    return 1 if any(code != 0 for *_, code in outcomes) else 0


def run_wizard() -> int:
    ui.say(f"¡Hola, {_first_name()}! Soy terra.", "Convierto tu infraestructura de AWS en código Terraform.")
    catalog = step_dependencies()
    identity = step_session()
    regions = step_regions()
    decisions = step_resume(identity, regions)
    regions = [r for r in regions if decisions.get(r) != SKIP]
    if not regions:
        console.print(f"\n {label('cancelado')}  No quedó ninguna región por ejecutar.\n")
        return 0
    types, toggles, values = [], [], {}
    if any(decisions.get(r) != RESUME for r in regions):
        types = step_services(catalog)
        toggles, values = step_options(types)
    return step_run(identity, regions, types, toggles, values, decisions)
