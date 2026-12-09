"""Dependency checks (versions come from the README)."""
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Requirement:
    id: str
    label: str
    binary: str
    args: tuple
    pattern: str
    minimum: str
    recommended: str
    required: bool
    install: str
    note: str = ""


REQUIREMENTS = (
    Requirement("terraform", "Terraform", "terraform", ("version",), r"Terraform v(\d+\.\d+\.\d+)",
                "1.8.0", "1.12.0", True, "brew install terraform  (https://developer.hashicorp.com/terraform/install)"),
    Requirement("aws", "AWS CLI", "aws", ("--version",), r"aws-cli/(\d+\.\d+\.\d+)",
                "2.0.0", "2.31.4", True, "brew install awscli  (https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)"),
    Requirement("jq", "jq", "jq", ("--version",), r"jq-(\d+\.\d+(?:\.\d+)?)",
                "1.6", "1.6", False, "brew install jq", "solo se usa para el reporte de seguridad"),
    Requirement("trivy", "trivy", "trivy", ("version",), r"Version:\s*(\d+\.\d+\.\d+)",
                "0.48.0", "0.67.0", False, "brew install trivy", "opcional, genera el reporte de seguridad"),
)


@dataclass
class CheckResult:
    req: Requirement
    status: str  # ok | outdated | too-old | missing | unknown
    version: str | None = None

    @property
    def blocking(self) -> bool:
        return self.req.required and self.status in ("missing", "too-old")


def parse_version(text: str | None) -> tuple[int, int, int] | None:
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return (int(m[1]), int(m[2]), int(m[3] or 0)) if m else None


def classify(req: Requirement, version: str | None) -> str:
    if version is None:
        return "missing"
    parsed = parse_version(version)
    if parsed is None:
        return "unknown"
    if parsed < parse_version(req.minimum):
        return "too-old"
    if parsed < parse_version(req.recommended):
        return "outdated"
    return "ok"


def check_tool(req: Requirement) -> CheckResult:
    if shutil.which(req.binary) is None:
        return CheckResult(req, "missing")
    try:
        proc = subprocess.run([req.binary, *req.args], capture_output=True, text=True, timeout=15)
        match = re.search(req.pattern, f"{proc.stdout}\n{proc.stderr}")
    except (OSError, subprocess.TimeoutExpired):
        match = None
    version = match[1] if match else None
    return CheckResult(req, classify(req, version) if version else "unknown", version)


def check_all() -> list[CheckResult]:
    with ThreadPoolExecutor(max_workers=len(REQUIREMENTS)) as pool:
        return list(pool.map(check_tool, REQUIREMENTS))
