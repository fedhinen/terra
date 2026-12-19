"""Engine flags offered under 'advanced options' and the argv builder."""
import re
import shlex
from dataclasses import dataclass
from typing import Callable

# (key, flag, label, hint)
TOGGLES = [
    ("merge", "-m", "Merge", "añadir al workspace existente en lugar de reemplazarlo"),
    ("singlefile", "-s", "Archivo único", "todo en un solo main.tf"),
    ("fast", "-f", "Modo rápido", "multihilo, experimental"),
    ("accept", "-a", "Aceptar plan", "acepta los cambios esperados del terraform plan"),
    ("datanet", "-dnet", "Data: VPC y subnets", "data sources en lugar de resources"),
    ("datasgs", "-dsgs", "Data: security groups", "data sources en lugar de resources"),
    ("datakms", "-dkms", "Data: llaves KMS", "data sources en lugar de resources"),
    ("datakey", "-dkey", "Data: key pairs", "data sources en lugar de resources"),
    ("log_streams", "--log-streams", "Log streams", "importa también los log streams de CloudWatch (efímeros)"),
    ("terragrunt", "--terragrunt", "Salida Terragrunt", "divide el resultado en unidades por capa de servicio"),
    ("warn", "-w", "Mostrar warnings", ""),
    ("status", "--status", "Mensajes STATUS", "cada 20 segundos"),
    ("debug", "-d", "Debug", "desactiva el modo rápido"),
    ("validate", "-v", "Solo validar", "valida el workspace y termina"),
]

_TAG_CHARS = re.compile(r"^[a-zA-Z0-9+\-=._:/@\s]+$")
_TYPE_LIST = re.compile(r"^[a-z][a-z0-9_]*(\s*,\s*[a-z][a-z0-9_]*)*$")


@dataclass(frozen=True)
class ValueOption:
    key: str
    flag: str
    label: str
    hint: str
    validate: Callable[[str], bool | str]
    only_for: tuple = ()  # show only when one of these types is selected

    def applies(self, types: list[str]) -> bool:
        return not self.only_for or any(t in self.only_for for t in types)


def _tag(value: str) -> bool | str:
    i = value.find(":")
    return (0 < i < len(value) - 1 and bool(_TAG_CHARS.match(value))) or "Formato clave:valor"


VALUE_OPTIONS = [
    ValueOption("exclude", "-e", "Excluir tipos", "ej. aws_security_group,aws_iam_role",
                lambda v: bool(_TYPE_LIST.match(v)) or "Usa nombres de tipo separados por coma"),
    ValueOption("skipname", "-sn", "Omitir por nombre", "recursos cuyo nombre contenga un texto",
                lambda v: bool(v.strip()) or "Escribe un texto"),
    ValueOption("ec2tag", "-ec2tag", "Filtrar EC2 por tag", "clave:valor", _tag, ("ec2", "aws_instance", "all")),
    ValueOption("tv", "-tv", "Versión del provider AWS", "X.Y.Z",
                lambda v: bool(re.match(r"^\d+\.\d+\.\d+$", v)) or "Formato X.Y.Z"),
]


def build_args(types: list[str], region: str, toggles=(), values=None) -> list[str]:
    values = values or {}
    args = ["-t", ",".join(types), "-r", region]
    args += [flag for key, flag, *_ in TOGGLES if key in toggles]
    for opt in VALUE_OPTIONS:
        if values.get(opt.key):
            args += [opt.flag, values[opt.key]]
    return args


def format_command(args: list[str]) -> str:
    return " ".join(["terra", *map(shlex.quote, args)])
