"""Service-layer units used by --terragrunt: which unit each Terraform type belongs to.

The units are the assessment's categories. A type is classified by the boto3 service
that reads it (``clfn`` in aws_dict), so dependency-only types such as
aws_lambda_permission or aws_iam_role_policy_attachment land with their service.
TYPE_OVERRIDES handles services that span several layers (EC2 mostly).
"""
from terra.patches import aws_dict

# Priority order: ties when breaking dependency cycles favour edges towards earlier units.
UNITS = [
    "networking", "security", "storage", "data", "containers",
    "compute", "analytics", "machinelearning", "integrations", "development",
]

FALLBACK_UNIT = "development"

_SERVICES = {
    "networking": [
        "ec2", "elb", "elbv2", "route53", "route53resolver", "route53domains",
        "route53-recovery-control-config", "route53-recovery-readiness", "cloudfront",
        "globalaccelerator", "directconnect", "networkmanager", "network-firewall",
        "vpc-lattice", "networkmonitor", "networkflowmonitor", "servicediscovery",
    ],
    "security": [
        "iam", "kms", "secretsmanager", "acm", "acm-pca", "waf", "waf-regional", "wafv2",
        "cognito-identity", "cognito-idp", "sso-admin", "identitystore", "organizations",
        "ram", "guardduty", "securityhub", "inspector", "inspector2", "macie2", "detective",
        "accessanalyzer", "shield", "fms", "securitylake", "rolesanywhere",
        "verifiedpermissions", "cloudhsmv2", "payment-cryptography", "signer",
        "auditmanager", "ds", "controltower",
    ],
    "storage": [
        "s3", "s3control", "s3outposts", "s3tables", "s3vectors", "efs", "fsx", "glacier",
        "backup", "storagegateway", "datasync", "dlm", "drs", "rbin",
    ],
    "data": [
        "rds", "dynamodb", "elasticache", "redshift", "redshift-serverless", "redshift-data",
        "docdb", "docdb-elastic", "neptune", "neptune-graph", "memorydb", "dax", "keyspaces",
        "qldb", "timestream-influxdb", "timestream-query", "timestream-write", "dsql", "sdb",
    ],
    "containers": ["ecs", "eks", "ecr", "ecr-public"],
    "compute": [
        "lambda", "autoscaling", "autoscaling-plans", "application-autoscaling", "batch",
        "apprunner", "workspaces", "workspaces-web", "appstream", "lightsail",
        "elasticbeanstalk", "imagebuilder", "serverlessrepo", "gamelift", "m2", "worklink",
    ],
    "analytics": [
        "athena", "glue", "emr", "emr-serverless", "emr-containers", "kafka", "kafkaconnect",
        "kinesis", "firehose", "kinesisanalytics", "kinesisanalyticsv2", "kinesisvideo",
        "lakeformation", "datazone", "dms", "mwaa", "kendra", "opensearch",
        "opensearchserverless", "es", "osis", "quicksight", "cleanrooms", "dataexchange",
        "datapipeline", "finspace", "finspace-data", "cloudsearch", "appflow",
    ],
    "machinelearning": [
        "sagemaker", "bedrock", "bedrock-agent", "bedrock-agentcore-control", "comprehend",
        "lex-models", "lexv2-models", "transcribe", "qbusiness",
    ],
    "integrations": [
        "apigateway", "apigatewayv2", "appsync", "sns", "sqs", "stepfunctions", "events",
        "pipes", "scheduler", "schemas", "mq", "appmesh", "transfer", "connect",
        "customer-profiles", "appintegrations", "ses", "sesv2", "pinpoint", "pinpoint-email",
        "pinpoint-sms-voice-v2", "chime-sdk-media-pipelines", "chime-sdk-voice", "ivs",
        "ivschat", "iot", "swf", "location", "notifications", "notificationscontacts",
        "mediaconvert", "medialive", "mediapackage", "mediapackagev2", "mediastore",
    ],
    "development": [
        "cloudwatch", "logs", "cloudtrail", "config", "cloudformation", "ssm", "ssm-contacts",
        "ssm-incidents", "ssmquicksetup", "servicecatalog", "servicecatalog-appregistry",
        "codebuild", "codecommit", "codedeploy", "codepipeline", "codeartifact",
        "codecatalyst", "codestar-connections", "codestar-notifications",
        "codeguru-reviewer", "codeguruprofiler", "cloud9", "xray", "synthetics", "rum",
        "evidently", "appconfig", "application-insights", "amp", "grafana",
        "internetmonitor", "observabilityadmin", "devops-guru", "devicefarm", "fis",
        "resiliencehub", "resource-groups", "resource-explorer-2", "service-quotas",
        "budgets", "ce", "cur", "invoicing", "license-manager", "opsworks", "cloudcontrol",
        "amplify",
    ],
}

CLFN_TO_UNIT = {svc: unit for unit, services in _SERVICES.items() for svc in services}

# EC2 reads VPC networking, instances and EBS alike: the default above is networking.
TYPE_OVERRIDES = {
    **{t: "compute" for t in (
        "aws_instance", "aws_ec2_host", "aws_ec2_fleet", "aws_ec2_capacity_reservation",
        "aws_ec2_instance_state", "aws_ec2_default_credit_specification",
        "aws_ec2_allowed_images_settings", "aws_ec2_image_block_public_access",
        "aws_launch_template", "aws_launch_configuration", "aws_key_pair",
        "aws_placement_group", "aws_spot_fleet_request", "aws_spot_instance_request",
        "aws_spot_datafeed_subscription", "aws_ami", "aws_ami_copy",
        "aws_ami_from_instance", "aws_ami_launch_permission", "aws_volume_attachment",
    )},
    **{t: "storage" for t in (
        "aws_ebs_volume", "aws_ebs_snapshot", "aws_ebs_snapshot_copy",
        "aws_ebs_snapshot_import", "aws_ebs_default_kms_key", "aws_ebs_encryption_by_default",
        "aws_snapshot_create_volume_permission",
    )},
}


def unit_for(tf_type: str) -> str | None:
    """The unit for a Terraform type, or None when it is not known (caller falls back)."""
    if tf_type in TYPE_OVERRIDES:
        return TYPE_OVERRIDES[tf_type]
    entry = aws_dict.aws_resources.get(tf_type)
    clfn = entry.get("clfn") if isinstance(entry, dict) else None
    return CLFN_TO_UNIT.get(clfn)
