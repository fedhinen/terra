"""Readable log output for the terra engine.

One place decides how every log record looks, so the ~500 `log.*` calls spread
over the code base do not need to be edited:

* stage lines ("Stage 3 of 10, ...") become headers, later lines of the same stage are details
* level icons: ✔ passed, ▲ warning, ✖ error, dim for debug
* "exit NNN" markers become a sentence that says what happened and what to do
* known messages are rewritten in Spanish (RULES); unknown ones pass through unchanged

Console output is coloured on a TTY; the log file gets the same text with timestamps and no colour.
"""
import logging
import os
import re
import sys

STAGE_RE = re.compile(r"^Stage (\d+) of (\d+)[,:]?\s*(.*)$", re.S)
EXIT_RE = re.compile(r"^exit (\d{3})\b")
PREFIX_RE = re.compile(r"^(?:-->>\s*|(?:INFO|ERROR|WARNING|WARN):\s*)")

# Kinds: ok (finished normally), stop (needs your action), error, info.
EXIT_CODES = {
    "001": ("info", "Terminó sin ejecutar la importación"),
    "002": ("error", "Terraform no está instalado o no está en el PATH"),
    "004": ("error", "No se pudo determinar la región: usa -r o configúrala en el AWS CLI"),
    "005": ("error", "Valor inválido en -ec2tag (formato clave:valor)"),
    "006": ("error", "-t stack no se puede combinar con otros tipos"),
    "007": ("error", "-i no se puede usar con varios tipos ni con 'all'"),
    "008": ("error", "Para -t stack falta el nombre: -i <stack>"),
    "009": ("stop", "No se encontraron recursos para el tipo indicado"),
    "010": ("error", "Error interno en la lista de recursos procesados"),
    "011": ("error", "Una dependencia ya no existe en AWS: revisa qué recurso la usa"),
    "012": ("ok", "Validación terminada, no se escribió ningún archivo"),
    "014": ("error", "Error al leer el stack de CloudFormation"),
    "015": ("error", "Tipo de recurso sin cliente de AWS asociado"),
    "016": ("error", "Tipo de recurso sin cliente de AWS asociado"),
    "019": ("error", "No se generó ningún archivo aws_*.tf para el recurso"),
    "020": ("error", "terraform validate falló después de los ajustes; revisa el detalle de arriba"),
    "021": ("error", "El plan falló: revisa plan2.json o ejecuta terraform plan en el workspace"),
    "022": ("error", "El plan destruiría recursos (¿hay un estado previo?). No se aplicó nada"),
    "023": ("stop", "El plan tiene cambios esperados. Revísalos con terraform plan y repite con -a para aceptarlos"),
    "024": ("stop", "Plan con cambios esperados. Aplícalo a mano con: terraform apply tfplan"),
    "025": ("error", "El plan cambiaría recursos de forma inesperada. No se aplicó nada"),
    "026": ("error", "El plan crearía recursos nuevos (inesperado). No se aplicó nada"),
    "027": ("error", "Posible error de importación: ejecuta el comando indicado arriba y reporta el detalle"),
    "028": ("stop", "No hay nada que fusionar"),
    "029": ("error", "Los imports previos no coinciden con el estado; no se puede fusionar"),
    "031": ("error", "No se encontró el archivo tfplan"),
    "032": ("error", "La validación final de Terraform falló"),
    "033": ("error", "Falta plan2.json al fusionar"),
    "034": ("error", "El plan posterior a la importación no quedó limpio: revisa terraform plan"),
    "035": ("error", "El plan posterior a la importación falló: revisa terraform plan"),
    "036": ("stop", "Interrumpido con Ctrl+C"),
    "037": ("error", "La versión de boto3 es insuficiente"),
    "038": ("error", "No se pudo escribir un archivo del workspace"),
    "039": ("error", "No se pudo escribir un archivo del workspace"),
    "040": ("error", "Error de AWS irrecuperable: revisa el detalle de arriba"),
    "041": ("stop", "El servicio no está habilitado en esta cuenta o región"),
    "042": ("error", "Error de AWS irrecuperable: revisa el detalle de arriba"),
}

STAGE_TITLES = [
    (r"^Terraform Initialise", "Inicializando Terraform"),
    (r"^Building core resource lists", "Construyendo la lista base de recursos"),
    (r"^Processing (\d+) resource types \(multi-threaded\)", r"Obteniendo \1 tipos de recurso (multihilo)"),
    (r"^getting resources", "Obteniendo recursos"),
    (r"^Processing \d+ resource types", "Obteniendo recursos"),
    (r"^getting stack (.+?) resources", r"Obteniendo recursos del stack \1"),
    (r"^Known Dependancies - Multi Threaded", "Dependencias conocidas (multihilo)"),
    (r"^Known Dependancies pass (\d+) \((\d+) entries\)", r"Dependencias conocidas: pasada \1 (\2 entradas)"),
    (r"^Known Dependancies: fixing tf files", "Dependencias conocidas: ajustando archivos .tf"),
    (r"^Known Dependancies", "Dependencias conocidas"),
    (r"^Detected Dependancies: starting", "Dependencias detectadas"),
    (r"^Dependancies Detection: Loop (\d+) fixing tf files", r"Dependencias detectadas: pasada \1, ajustando archivos .tf"),
    (r"^Penultimate Terraform Plan", "Plan de Terraform previo a importar"),
    (r"^Final Terraform Validation", "Validación final de Terraform"),
    (r"^Terraform import via apply of tfplan", "Importando al estado (terraform apply del plan de importación)"),
    (r"^Post Import Plan Check", "Verificación del plan posterior a la importación"),
    (r"^Skipping post-import plan check - Stage 7 was clean", "Verificación omitida: el plan previo estaba limpio"),
    (r"^Passed post import check - No changes in plan", "Verificación superada: sin cambios en el plan"),
    (r"^Passed post import check - known drift only", "Verificación superada: solo desvíos conocidos e inocuos"),
    (r"^Completed", "Completado"),
]

# (pattern, replacement). An empty replacement drops the line.
RULES = [
    (r"^terra (v\S+) started at (\S+ \d\d:\d\d:\d\d).*", r"@@BANNER terra \1  ·  \2"),
    (r"^terra started at .*", ""),
    (r"^Logical cores: (\d+)", r"Núcleos: \1"),
    (r"^boto3 version: (.+)", r"boto3 \1"),
    (r"^Credentials Type = (.+)", r"Credenciales: \1"),
    (r"^Is SSO login = True", "Sesión SSO: sí"),
    (r"^Is SSO login = False", "Sesión SSO: no"),
    (r"^Terraform version: (\S+) AWS provider version: (\S+)", r"Terraform \1 · provider AWS \2"),
    (r"^Using region: (\S+) account: (\S+) profile: (\S+)", r"Región \1 · cuenta \2 · perfil \3"),
    (r"^region set from aws cli / environment variables as (\S+)", r"Región tomada del AWS CLI o del entorno: \1"),
    (r"^Validate and Test Plan\s*\.*", "Validando la configuración"),
    (r"^Valid Configuration\.?$", "Configuración válida"),
    (r"^PASSED: Valid Configuration\.?$", "Configuración válida"),
    (r"^PASSED: Terraform Initialise OK", "Terraform inicializado"),
    (r"^PASSED: aws_\*\.tf and import__\*\.tf file counts match = (\d+)", r"\1 recursos con su bloque de importación"),
    (r"^PASSED: import count = file counts = (\d+)", r"Se importarán \1 recursos (coincide con los archivos)"),
    (r"^PASSED: import count (\d+) \+ already in state = file counts = (\d+)",
     r"Se importarán \1 recursos; el resto de los \2 ya estaba en el estado"),
    # resume
    (r"^To continue from here: terra --resume -r (\S+)", r"@@OK Para continuar desde aquí: terra --resume -r \1"),
    (r"^Resuming in workspace: (.*)", r"Retomando en el workspace \1"),
    (r"^Manifest found: last completed stage (\d+), resuming at stage (\d+)", r"Última etapa completada: \1 · se retoma en la etapa \2"),
    (r"^Resume: skipping (\d+) resource types already fetched, (\d+) left", r"Retomando: se omiten \1 tipos ya obtenidos, faltan \2"),
    (r"^Resume: Stage 4 terraform plan already done, re-applying fixes only", "Retomando: el plan de la etapa 4 ya se hizo; solo se reaplican los ajustes"),
    (r"^Resume: continuing dependency loop (\d+) \(after its terraform plan\)", r"Retomando la pasada \1 de dependencias después de su plan"),
    (r"^Resume: continuing dependency loop (\d+) \(before its terraform plan\)", r"Retomando la pasada \1 de dependencias antes de su plan"),
    (r"^Resume: fixing (\d+) previously generated resource files", r"Retomando: se ajustan \1 archivos generados previamente"),
    (r"^Resume: re-applying fixes to (\d+) generated resource files", r"Retomando: se reaplicarán los ajustes a \1 archivos generados"),
    (r"^Resume: core resource lists not in the checkpoint, rebuilding them", "Retomando: las listas base no estaban guardadas, se reconstruyen"),
    (r"^PASSED: All resources already imported.*", "Todos los recursos ya estaban importados, no hay nada que hacer"),
    (r"^PASSED: No changes in plan", "El plan no tiene cambios"),
    (r"^PASSED: importing expected number of resources = (\d+)", r"Se importará el número esperado de recursos: \1"),
    (r"^(Retry )?Plan: (\d+) to import, (\d+) to add, (\d+) to change, (\d+) to destroy",
     r"\1Plan: \2 por importar · \3 por crear · \4 por cambiar · \5 por destruir"),
    (r"^Processing (\d+) new detected dependencies loop (\d+)", r"Procesando \1 dependencias nuevas (pasada \2)"),
    (r"^Processing (\d+) new detected dependencies\.*", r"Procesando \1 dependencias nuevas"),
    (r"^Processing (\d+) resource types\.*", r"Procesando \1 tipos de recurso"),
    (r"^No Detected Dependancies", "Sin dependencias nuevas"),
    (r"^terra wrap up started at .*", ""),
    (r"^trivy not installed, skipping security check", "trivy no está instalado: se omite el análisis de seguridad"),
    (r"^Securing sensitive files\.*", "Protegiendo archivos sensibles"),
    (r"^Single file mode \.*", "Modo archivo único"),
    (r"^Successfully merged (\d+) files into main\.tf", r"\1 archivos unidos en main.tf"),
    (r"^terra execution time h:mm:ss :(.*)", r"Duración: \1"),
    (r"^Terraform files & state in sub-directory: (.*)", r"@@OK Archivos y estado de Terraform en \1"),
    (r"^Retry succeeded - transient error resolved", "El reintento funcionó: era un error transitorio"),
    (r"^Excluding (?:type )?(\S+)", r"Excluido: \1"),
    (r"^Merging (\S+)", r"Modo merge: \1"),
    # plan outcome
    (r"^plan will destroy resources! - unexpected, is there existing state \?", "El plan destruiría recursos: ¿hay un estado previo en este workspace?"),
    (r"^plan will change resources! - unexpected", "El plan cambiaría recursos de forma inesperada"),
    (r"^plan will add resources! - unexpected", "El plan crearía recursos nuevos (inesperado)"),
    (r"^look at plan2\.json - or run terraform plan", "Revisa plan2.json o ejecuta terraform plan dentro del workspace"),
    (r"^Plan 2 errors persist after retry - check plan2\.json - or run terraform plan", "El plan 2 sigue fallando tras reintentar. Revisa plan2.json o ejecuta terraform plan"),
    (r"^Plan 2 errors exiting - check plan2\.json - or run terraform plan", "El plan 2 falló. Revisa plan2.json o ejecuta terraform plan"),
    (r"^Unexpected plan changes found in Terraform Plan for resource: (\S+)", r"Cambio inesperado en el plan: \1"),
    (r"^Planned changes found in Terraform Plan for type: (\S+) (\S+)", r"Cambio esperado en el plan: \2 (\1)"),
    (r"^plan will change (\d+) resources! - these are expected changes only.*", r"El plan cambiará \1 recursos. Son cambios esperados y sin consecuencias"),
    (r"^Check the planned changes in these resources listed below by running: terraform plan", "Revísalos con terraform plan dentro del workspace:"),
    (r"^You can check the changes by running 'terraform plan' in (.*)", r"Revisa los cambios con terraform plan en \1"),
    (r"^Then rerun the same terra command and add the '-a' flag.*", "Después repite el mismo comando de terra agregando -a para aceptarlos"),
    (r"^All changes are force_destroy only - automatically continuing", "Los cambios son solo force_destroy: se continúa automáticamente"),
    (r"^No aws_\*\.tf files found for this resource, exiting \.*", "No se generó ningún archivo aws_*.tf para este recurso"),
    (r"^Validation after fix failed - exiting", "La validación falló después de los ajustes"),
    (r"^No import\*\.tf files found - nothing to import, exiting \.*", "No hay archivos import*.tf: no hay nada que importar"),
    (r"^Confirm the resource type exists in your account: (\S+) & region: (\S+)", r"Confirma que el tipo existe en la cuenta \1 y la región \2"),
    (r"^Ctrl-C pressed\.", "Ctrl+C: se interrumpe la ejecución"),
    # dependencies that are gone from AWS
    (r"^(\S+) does not exist (\S+) (\d+)$", r"\1 ya no existe en AWS; se usará su id como texto (\2:\3)"),
    (r"^Replaced references to (\d+) missing resource\(s\) with their literal id in (\d+) file\(s\): (.*)",
     r"Referencias a \1 recurso(s) inexistente(s) reemplazadas por su id en \2 archivo(s): \3"),
    # environment and credentials
    (r"^Unable to locate credentials", "No se encontraron credenciales de AWS"),
    (r"^could not find valid login creds", "No hay credenciales válidas de AWS"),
    (r"^Failed to connect to AWS - check network connectivity, exiting \.*", "No hay conexión con AWS: revisa tu red o proxy"),
    (r"^STS Authorization Error: ExpiredToken, exiting \.*", "La sesión de AWS expiró (ExpiredToken): renueva tus credenciales"),
    (r"^no executable found for command 'terraform'", "No se encontró el ejecutable de terraform"),
    (r"^region is required - set in AWS cli or pass with -r", "Falta la región: configúrala en el AWS CLI o usa -r"),
    (r"^type is recommended eg:.*", "Sin -t se importará todo (conviene indicar un tipo, ej. -t aws_vpc)"),
]
_COMPILED = [(re.compile(p, re.S), r) for p, r in RULES]
_TITLES = [(re.compile(p, re.S), r) for p, r in STAGE_TITLES]
_TYPES_RE = re.compile(r"^---<><> (\S+) Id=(\S+) exclude=(.*)$")

ANSI = {"reset": "\033[0m", "dim": "\033[2m", "bold": "\033[1m", "cyan": "\033[36m",
        "green": "\033[32m", "yellow": "\033[33m", "red": "\033[31m"}


def use_color(stream=None) -> bool:
    stream = stream or sys.stdout
    return hasattr(stream, "isatty") and stream.isatty() and "NO_COLOR" not in os.environ


def _title(text: str) -> str:
    text = text.strip().rstrip(".").strip()
    for rx, repl in _TITLES:
        if rx.search(text):
            return rx.sub(repl, text, count=1)
    return text


class Renderer:
    """Turns log records into display text. Keeps the stage/exit state, so use one instance per handler."""

    def __init__(self, color: bool = False):
        self.color = color
        self.stage = None
        self.last_error = False
        self.seen_warnings = set()

    def paint(self, text: str, *styles: str) -> str:
        if not self.color or not styles:
            return text
        return "".join(ANSI[s] for s in styles) + text + ANSI["reset"]

    def render(self, record: logging.LogRecord) -> str | None:
        """Return the text to show, or None to drop the record."""
        raw = record.getMessage()
        blank = "\n" if raw.startswith("\n") else ""
        msg = PREFIX_RE.sub("", raw.strip("\n").strip())
        if not msg:
            return blank.strip("\n") or None

        if record.levelno == logging.WARNING:
            # The same warning repeats once per referencing resource; show it once.
            if msg in self.seen_warnings:
                return None
            self.seen_warnings.add(msg)

        error = record.levelno >= logging.ERROR
        previous_error, self.last_error = self.last_error, error

        if record.levelno <= logging.DEBUG:
            return self._indent(msg, self.paint("·", "dim"), "dim")

        m = EXIT_RE.match(msg)
        if m:
            return self._exit_line(m.group(1), previous_error)

        m = STAGE_RE.match(msg)
        if m:
            return self._stage(int(m.group(1)), int(m.group(2)), _title(m.group(3)))

        if re.match(r"^(terraform|cd) ", msg):
            return self._indent(msg, self.paint("$", "dim"), "dim")

        m = _TYPES_RE.match(msg)
        if m:
            kinds, rid, excl = m.groups()
            extra = (f" · id {rid}" if rid != "None" else "") + (f" · excluye {excl}" if excl not in ("[]", "") else "")
            return self._indent(f"Tipos: {kinds}{extra}", " ")

        passed = msg.startswith("PASSED:")
        text, kind = self._rewrite(msg)
        if text is None:
            return None
        if text.startswith("@@BANNER "):
            return self.paint(text[9:], "bold", "cyan")
        if kind == "ok" or passed:
            return blank + self._indent(text, self.paint("✔", "green"))
        if record.levelno >= logging.ERROR:
            return blank + self._indent(text, self.paint("✖", "red"), "red")
        if record.levelno == logging.WARNING:
            return blank + self._indent(text, self.paint("▲", "yellow"), "yellow")
        return blank + self._indent(text, " ")

    # -- pieces ------------------------------------------------------------
    def _rewrite(self, msg: str):
        passed = msg.startswith("PASSED:")
        for rx, repl in _COMPILED:
            if rx.search(msg):
                out = rx.sub(repl, msg, count=1) if repl else ""
                if not out:
                    return None, None
                if out.startswith("@@OK "):
                    return out[5:], "ok"
                return out, ("ok" if passed else None)
        return (msg[len("PASSED:"):].strip() if passed else msg), None

    def _stage(self, number: int, total: int, title: str) -> str:
        if number == self.stage:
            return self._indent(title, self.paint("·", "dim"))
        self.stage = number
        head = self.paint(f"▶ [{number}/{total}] {title}", "bold", "cyan")
        return f"\n{head}"

    def _exit_line(self, code: str, previous_error: bool) -> str | None:
        kind, text = EXIT_CODES.get(code, ("error", "Terminó antes de tiempo"))
        if code == "001" and not previous_error:
            return None  # `terra -l` also ends with "exit 001"; nothing to explain
        icon, style = {"ok": ("✔", "green"), "stop": ("▲", "yellow"), "error": ("✖", "red"), "info": ("■", "dim")}[kind]
        line = f"{self.paint(icon, style)}  {self.paint(f'Terminó (código {code}): {text}', style, 'bold')}"
        return "\n" + "   " + line

    def _indent(self, text: str, icon: str, style: str | None = None) -> str:
        lines = text.splitlines() or [""]
        first = f"   {icon}  {self.paint(lines[0], style) if style else lines[0]}"
        rest = [f"      {self.paint(l, style) if style else l}" for l in lines[1:]]
        return "\n".join([first, *rest])


class ConsoleFormatter(logging.Formatter):
    def __init__(self, color: bool | None = None):
        super().__init__()
        self.renderer = Renderer(use_color() if color is None else color)

    def format(self, record):
        return self.renderer.render(record) or ""


class FileFormatter(logging.Formatter):
    """Same text, no colour, with a time stamp and the level on the first line."""

    def __init__(self):
        super().__init__()
        self.renderer = Renderer(False)

    def format(self, record):
        text = self.renderer.render(record)
        if not text:
            return ""
        return f"{self.formatTime(record, '%H:%M:%S')} {record.levelname:<7} {text.strip(chr(10)).lstrip()}"


class QuietFileHandler(logging.FileHandler):
    """File handler that skips records the formatter dropped (empty text)."""

    def emit(self, record):
        if self.format(record):
            super().emit(record)
