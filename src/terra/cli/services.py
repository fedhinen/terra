"""Grouping of the engine's type codes for the picker (presentation only)."""
import re

# Codes the engine adds later and that are missing here land under "Otros".
CATEGORIES = [
    ("Redes y entrega", ["net", "vpc", "subnet", "igw", "natgw", "security_group", "privatelink", "tgw", "cloudwan", "nfw", "vpclattice", "route53", "cloudfront", "lb"]),
    ("Cómputo", ["ec2", "spot", "autoscaling", "lambda", "apprunner", "batch", "workspaces", "appstream"]),
    ("Contenedores", ["ecs", "eks", "ecr"]),
    ("Bases de datos", ["rds", "aurora", "dynamodb", "elasticache", "redshift"]),
    ("Almacenamiento", ["s3", "s3tables", "efs"]),
    ("Seguridad e identidad", ["iam", "users", "groups", "kms", "secrets", "acm", "waf", "wafv2", "cognito", "sso", "org", "ram"]),
    ("Analítica y datos", ["athena", "glue", "glue2", "emr", "msk", "kinesis", "lf", "datazone", "dms", "mwaa", "kendra"]),
    ("Machine learning", ["sagemaker", "bedrock"]),
    ("Integración y aplicaciones", ["api", "eb", "sns", "sqs", "sfn", "appmesh", "transfer", "connect"]),
    ("Gestión y desarrollo", ["cw", "cloudtrail", "config", "cloudform", "params", "ssmpatches", "sc", "code", "artifact", "cloud9"]),
]

_TERRAFORM_TYPE = re.compile(r"^aws_[a-z0-9_]+$")


def group_catalog(catalog: list[dict]) -> list[tuple[str, list[dict]]]:
    by_code = {s["code"]: s for s in catalog}
    used: set[str] = set()
    groups = []
    for name, codes in CATEGORIES:
        services = [by_code[c] for c in codes if c in by_code]
        used.update(s["code"] for s in services)
        if services:
            groups.append((name, services))
    rest = [s for s in catalog if s["code"] not in used]
    if rest:
        groups.append(("Otros", rest))
    return groups


def resolve_tokens(text: str, catalog: list[dict]) -> tuple[list[str], list[str]]:
    """Parse 'vpc, ec2 apigw aws_sqs_queue' into (engine codes, unknown tokens)."""
    lookup = {}
    for s in catalog:
        lookup[s["code"]] = s["code"]
        for alias in s["aliases"]:
            lookup[alias] = s["code"]
    codes, unknown = [], []
    for token in filter(None, re.split(r"[\s,]+", text)):
        code = lookup.get(token) or (token if _TERRAFORM_TYPE.match(token) else None)
        if code is None:
            unknown.append(token)
        elif code not in codes:
            codes.append(code)
    return codes, unknown
