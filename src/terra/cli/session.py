"""AWS session helpers (credentials, regions, profiles) built on boto3."""
import os
import re
from dataclasses import dataclass

import boto3
from botocore.exceptions import (
    ClientError, EndpointConnectionError, ConnectTimeoutError, NoCredentialsError,
    NoRegionError, ProfileNotFound, TokenRetrievalError,
)

REGION_RE = re.compile(r"^[a-z]{2}-[a-z]+-\d{1,2}$")  # same rule the engine enforces

# Enabled by default in every account; used when ec2:DescribeRegions is denied.
FALLBACK_REGIONS = [
    "ap-northeast-1", "ap-northeast-2", "ap-northeast-3", "ap-south-1", "ap-southeast-1", "ap-southeast-2",
    "ca-central-1", "eu-central-1", "eu-north-1", "eu-west-1", "eu-west-2", "eu-west-3",
    "sa-east-1", "us-east-1", "us-east-2", "us-west-1", "us-west-2",
]

HINTS = {
    "expired": "Las credenciales temporales expiraron. Renuévalas y vuelve a ejecutar terra.",
    "sso": "La sesión SSO no está activa. Ejecuta: aws sso login --profile <perfil>",
    "no-credentials": "No hay credenciales. Define AWS_PROFILE o AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY, o ejecuta: aws login",
    "no-profile": "El perfil indicado en AWS_PROFILE no existe en ~/.aws/config.",
    "invalid": "Las credenciales no son válidas (clave incorrecta o revocada).",
    "network": "No hay conexión con AWS. Revisa tu red o proxy.",
    "other": "AWS rechazó la solicitud.",
}


@dataclass
class Identity:
    ok: bool
    account: str = ""
    arn: str = ""
    reason: str = ""
    detail: str = ""


def classify_error(exc: Exception) -> str:
    if isinstance(exc, ProfileNotFound):
        return "no-profile"
    if isinstance(exc, NoCredentialsError):
        return "no-credentials"
    if isinstance(exc, TokenRetrievalError):
        return "sso"
    if isinstance(exc, (EndpointConnectionError, ConnectTimeoutError)):
        return "network"
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        if "Expired" in code:
            return "expired"
        if code in ("InvalidClientTokenId", "SignatureDoesNotMatch", "UnrecognizedClientException"):
            return "invalid"
    if "sso" in str(exc).lower():
        return "sso"
    return "other"


def get_identity() -> Identity:
    """Equivalent of `aws sts get-caller-identity`, using the same credential chain as the engine."""
    try:
        session = boto3.Session()
        try:
            sts = session.client("sts")
        except NoRegionError:
            sts = session.client("sts", region_name="us-east-1")
        data = sts.get_caller_identity()
        return Identity(True, account=data["Account"], arn=data["Arn"])
    except Exception as exc:  # classify everything; the wizard decides what to do
        return Identity(False, reason=classify_error(exc), detail=str(exc).splitlines()[0] if str(exc) else type(exc).__name__)


def credential_source() -> str:
    if os.environ.get("AWS_ACCESS_KEY_ID"):
        return "variables de entorno (temporales)" if os.environ.get("AWS_SESSION_TOKEN") else "variables de entorno"
    profile = os.environ.get("AWS_PROFILE")
    return f"perfil {profile}" if profile else "perfil por defecto"


def list_profiles() -> list[str]:
    try:
        return sorted(boto3.Session().available_profiles)
    except Exception:
        return []


def use_profile(profile: str) -> None:
    """Switch this process (and the engine it launches) to a named profile.

    Static credentials in the environment would override the profile, so drop them.
    """
    os.environ["AWS_PROFILE"] = profile
    for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        os.environ.pop(key, None)


def default_region() -> str | None:
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    if not region:
        try:
            region = boto3.Session().region_name
        except Exception:
            region = None
    return region if region and REGION_RE.match(region) else None


def list_enabled_regions(seed: str | None = None) -> tuple[list[str], bool]:
    """Returns (regions, used_fallback)."""
    try:
        client = boto3.Session().client("ec2", region_name=seed or "us-east-1")
        names = sorted(r["RegionName"] for r in client.describe_regions()["Regions"])
        names = [n for n in names if REGION_RE.match(n)]
        if names:
            return names, False
    except Exception:
        pass
    return list(FALLBACK_REGIONS), True
