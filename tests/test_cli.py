import os
import sys

import pytest
from botocore.exceptions import ClientError, NoCredentialsError, ProfileNotFound

from terra import cli
from terra.cli import checks, options, services, session

CATALOG = [
    {"code": "vpc", "aliases": [], "description": "VPCs", "types": ["aws_vpc"]},
    {"code": "api", "aliases": ["apigw"], "description": "API Gateway", "types": []},
    {"code": "brandnew", "aliases": [], "description": "x", "types": []},
]


def test_version_parsing_and_classification():
    terraform = next(r for r in checks.REQUIREMENTS if r.id == "terraform")
    assert checks.parse_version("Terraform v1.12.1") == (1, 12, 1)
    assert checks.classify(terraform, None) == "missing"
    assert checks.classify(terraform, "1.7.5") == "too-old"
    assert checks.classify(terraform, "1.9.5") == "outdated"
    assert checks.classify(terraform, "1.12.0") == "ok"


def test_only_required_tools_block():
    by_id = {r.id: r for r in checks.REQUIREMENTS}
    assert checks.CheckResult(by_id["terraform"], "missing").blocking
    assert checks.CheckResult(by_id["aws"], "too-old", "1.0.0").blocking
    assert not checks.CheckResult(by_id["jq"], "missing").blocking
    assert not checks.CheckResult(by_id["terraform"], "outdated", "1.9.5").blocking


def test_classify_error():
    assert session.classify_error(NoCredentialsError()) == "no-credentials"
    assert session.classify_error(ProfileNotFound(profile="x")) == "no-profile"
    expired = ClientError({"Error": {"Code": "ExpiredToken", "Message": "m"}}, "GetCallerIdentity")
    assert session.classify_error(expired) == "expired"
    invalid = ClientError({"Error": {"Code": "InvalidClientTokenId", "Message": "m"}}, "GetCallerIdentity")
    assert session.classify_error(invalid) == "invalid"
    assert session.classify_error(RuntimeError("boom")) == "other"


def test_use_profile_drops_static_credentials(monkeypatch):
    for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(key, "x")
    monkeypatch.setenv("AWS_PROFILE", "old")
    session.use_profile("dev")
    assert os.environ["AWS_PROFILE"] == "dev"
    assert not any(k in os.environ for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"))
    monkeypatch.undo()


def test_default_region_ignores_invalid(monkeypatch):
    monkeypatch.setenv("AWS_REGION", "eu-west-1")
    assert session.default_region() == "eu-west-1"
    monkeypatch.setenv("AWS_REGION", "nonsense")
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", os.devnull)
    assert session.default_region() is None


def test_group_catalog_keeps_unknown_under_otros():
    groups = services.group_catalog(CATALOG)
    assert [name for name, _ in groups] == ["Redes y entrega", "Integración y aplicaciones", "Otros"]
    assert groups[-1][1][0]["code"] == "brandnew"


def test_every_engine_code_has_a_category():
    from terra.aws.resources import service_catalog
    groups = dict(services.group_catalog(service_catalog()))
    assert "Otros" not in groups


def test_resolve_tokens():
    assert services.resolve_tokens("vpc, apigw  api,aws_sqs_queue nope", CATALOG) == (
        ["vpc", "api", "aws_sqs_queue"], ["nope"])


def test_build_args_and_format():
    args = options.build_args(
        ["vpc", "ec2"], "eu-west-1", ["merge", "singlefile", "datanet"],
        {"exclude": "aws_security_group", "ec2tag": "project:my value"})
    assert args == ["-t", "vpc,ec2", "-r", "eu-west-1", "-m", "-s", "-dnet",
                    "-e", "aws_security_group", "-ec2tag", "project:my value"]
    assert options.format_command(args).endswith("-ec2tag 'project:my value'")


def test_value_validators_and_applicability():
    by_key = {o.key: o for o in options.VALUE_OPTIONS}
    assert by_key["ec2tag"].validate("project:my value") is True
    assert by_key["ec2tag"].validate("novalue") != True  # noqa: E712 (returns a message)
    assert by_key["tv"].validate("6.20.0") is True and by_key["tv"].validate("6.20") != True  # noqa: E712
    assert by_key["exclude"].validate("aws_security_group,aws_iam_role") is True
    assert by_key["exclude"].validate("a;b") != True  # noqa: E712
    assert by_key["ec2tag"].applies(["ec2"]) and not by_key["ec2tag"].applies(["s3"])


def test_arguments_bypass_the_wizard(monkeypatch):
    called = {}
    monkeypatch.setattr(sys, "argv", ["terra", "-t", "vpc"])
    monkeypatch.setattr("terra.main.main", lambda: called.setdefault("engine", True))
    cli.main()
    assert called == {"engine": True}


def test_no_arguments_without_tty_goes_to_engine(monkeypatch):
    called = {}
    monkeypatch.setattr(sys, "argv", ["terra"])
    monkeypatch.setattr("terra.cli.ui.is_interactive", lambda: False)
    monkeypatch.setattr("terra.main.main", lambda: called.setdefault("engine", True))
    cli.main()
    assert called == {"engine": True}
