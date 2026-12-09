"""Service module imports and registry for terra resource dispatch."""

from terra.queries import aws_acm
from terra.queries import aws_amp
from terra.queries import aws_amplify
from terra.queries import aws_athena
from terra.queries import aws_autoscaling
from terra.queries import aws_apigateway
from terra.queries import aws_apigatewayv2
from terra.queries import aws_appmesh
from terra.queries import aws_application_autoscaling
from terra.queries import aws_appstream
from terra.queries import aws_batch
from terra.queries import aws_backup
from terra.queries import aws_bedrock
from terra.queries import aws_bedrock_agent
from terra.queries import aws_bedrock_agentcore_control
from terra.queries import aws_cleanrooms
from terra.queries import aws_cloud9
from terra.queries import aws_cloudformation
from terra.queries import aws_cloudfront
from terra.queries import aws_cloudtrail
from terra.queries import aws_cloudwatch
from terra.queries import aws_codebuild
from terra.queries import aws_codecommit
from terra.queries import aws_codeartifact
from terra.queries import aws_codedeploy
from terra.queries import aws_codepipeline
from terra.queries import aws_codeguruprofiler
from terra.queries import aws_codestar_notifications
from terra.queries import aws_cognito_identity
from terra.queries import aws_cognito_idp
from terra.queries import aws_config
from terra.queries import aws_connect
from terra.queries import aws_customer_profiles
from terra.queries import aws_datazone
from terra.queries import aws_devops_guru
from terra.queries import aws_directconnect
from terra.queries import aws_dms
from terra.queries import aws_docdb
from terra.queries import aws_ds
from terra.queries import aws_dynamodb
from terra.queries import aws_kms
from terra.queries import aws_ec2
from terra.queries import aws_ecs
from terra.queries import aws_efs
from terra.queries import aws_ecr_public
from terra.queries import aws_ecr
from terra.queries import aws_eks
from terra.queries import aws_elasticache
from terra.queries import aws_elbv2
from terra.queries import aws_emr
from terra.queries import aws_events
from terra.queries import aws_firehose
from terra.queries import aws_glue
from terra.queries import aws_guardduty
from terra.queries import aws_iam
from terra.queries import aws_kafka
from terra.queries import aws_kendra
from terra.queries import aws_kinesis
from terra.queries import aws_logs
from terra.queries import aws_lakeformation
from terra.queries import aws_lambda
from terra.queries import aws_license_manager
from terra.queries import aws_lightsail
from terra.queries import aws_memorydb
from terra.queries import aws_mwaa
from terra.queries import aws_neptune
from terra.queries import aws_network_firewall
from terra.queries import aws_networkmanager
from terra.queries import aws_organizations
from terra.queries import aws_opensearchserverless
from terra.queries import aws_ram
from terra.queries import aws_rds
from terra.queries import aws_redshift
from terra.queries import aws_redshift_serverless
from terra.queries import aws_resource_explorer_2
from terra.queries import aws_route53
from terra.queries import aws_route53resolver
from terra.queries import aws_s3
from terra.queries import aws_s3control
from terra.queries import aws_s3tables
from terra.queries import aws_s3vectors
from terra.queries import aws_sagemaker
from terra.queries import aws_schemas
from terra.queries import aws_scheduler
from terra.queries import aws_securityhub
from terra.queries import aws_secretsmanager
from terra.queries import aws_servicecatalog
from terra.queries import aws_servicediscovery
from terra.queries import aws_shield
from terra.queries import aws_ses
from terra.queries import aws_sesv2
from terra.queries import aws_signer
from terra.queries import aws_sns
from terra.queries import aws_sqs
from terra.queries import aws_ssm
from terra.queries import aws_sso_admin
from terra.queries import aws_transfer
from terra.queries import aws_vpc_lattice
from terra.queries import aws_waf
from terra.queries import aws_wafv2
from terra.queries import aws_workspaces
from terra.queries import aws_workspaces_web
from terra.queries import aws_xray

from terra.patches import needid_dict
from terra.patches import aws_no_import
from terra.patches import aws_not_implemented

# Security Fix #2: Module registry to replace eval()
# This prevents arbitrary code execution via eval()
AWS_RESOURCE_MODULES = {
    'acm': aws_acm,
    'amp': aws_amp,
    'amplify': aws_amplify,
    'athena': aws_athena,
    'autoscaling': aws_autoscaling,
    'apigateway': aws_apigateway,
    'apigatewayv2': aws_apigatewayv2,
    'appmesh': aws_appmesh,
    'application-autoscaling': aws_application_autoscaling,
    'application_autoscaling': aws_application_autoscaling,
    'appstream': aws_appstream,
    'batch': aws_batch,
    'backup': aws_backup,
    'bedrock': aws_bedrock,
    'bedrock-agent': aws_bedrock_agent,
    'bedrock_agent': aws_bedrock_agent,
    'bedrock-agentcore-control': aws_bedrock_agentcore_control,
    'cleanrooms': aws_cleanrooms,
    'cloud9': aws_cloud9,
    'cloudformation': aws_cloudformation,
    'cloudfront': aws_cloudfront,
    'cloudtrail': aws_cloudtrail,
    'cloudwatch': aws_cloudwatch,
    'codebuild': aws_codebuild,
    'codecommit': aws_codecommit,
    'codeartifact': aws_codeartifact,
    'codedeploy': aws_codedeploy,
    'codepipeline': aws_codepipeline,
    'codeguruprofiler': aws_codeguruprofiler,
    'codestar-notifications': aws_codestar_notifications,
    'codestar_notifications': aws_codestar_notifications,
    'cognito-identity': aws_cognito_identity,
    'cognito_identity': aws_cognito_identity,
    'cognito-idp': aws_cognito_idp,
    'cognito_idp': aws_cognito_idp,
    'config': aws_config,
    'connect': aws_connect,
    'customer-profiles': aws_customer_profiles,
    'customer_profiles': aws_customer_profiles,
    'datazone': aws_datazone,
    'devops-guru': aws_devops_guru,
    'directconnect': aws_directconnect,
    'dms': aws_dms,
    'docdb': aws_docdb,
    'ds': aws_ds,
    'dynamodb': aws_dynamodb,
    'kms': aws_kms,
    'ec2': aws_ec2,
    'ecs': aws_ecs,
    'efs': aws_efs,
    'ecr-public': aws_ecr_public,
    'ecr_public': aws_ecr_public,
    'ecr': aws_ecr,
    'eks': aws_eks,
    'elasticache': aws_elasticache,
    'elbv2': aws_elbv2,
    'emr': aws_emr,
    'events': aws_events,
    'firehose': aws_firehose,
    'glue': aws_glue,
    'guardduty': aws_guardduty,
    'iam': aws_iam,
    'kafka': aws_kafka,
    'kendra': aws_kendra,
    'kinesis': aws_kinesis,
    'logs': aws_logs,
    'lakeformation': aws_lakeformation,
    'lambda': aws_lambda,
    'license-manager': aws_license_manager,
    'license_manager': aws_license_manager,
    'lightsail': aws_lightsail,
    'memorydb': aws_memorydb,
    'mwaa': aws_mwaa,
    'neptune': aws_neptune,
    'network-firewall': aws_network_firewall,
    'network_firewall': aws_network_firewall,
    'networkmanager': aws_networkmanager,
    'organizations': aws_organizations,
    'opensearchserverless': aws_opensearchserverless,
    'ram': aws_ram,
    'rds': aws_rds,
    'redshift': aws_redshift,
    'redshift-serverless': aws_redshift_serverless,
    'redshift_serverless': aws_redshift_serverless,
    'resource-explorer-2': aws_resource_explorer_2,
    'resource_explorer_2': aws_resource_explorer_2,
    'route53': aws_route53,
    'route53resolver': aws_route53resolver,
    's3': aws_s3,
    's3control': aws_s3control,
    's3tables': aws_s3tables,
    's3vectors': aws_s3vectors,
    'sagemaker': aws_sagemaker,
    'schemas': aws_schemas,
    'scheduler': aws_scheduler,
    'securityhub': aws_securityhub,
    'secretsmanager': aws_secretsmanager,
    'servicecatalog': aws_servicecatalog,
    'servicediscovery': aws_servicediscovery,
    'shield': aws_shield,
    'ses': aws_ses,
    'sesv2': aws_sesv2,
    'signer': aws_signer,
    'sns': aws_sns,
    'sqs': aws_sqs,
    'ssm': aws_ssm,
    'sso-admin': aws_sso_admin,
    'sso_admin': aws_sso_admin,
    'transfer': aws_transfer,
    'vpc-lattice': aws_vpc_lattice,
    'vpc_lattice': aws_vpc_lattice,
    'waf': aws_waf,
    'wafv2': aws_wafv2,
    'workspaces': aws_workspaces,
    'workspaces-web': aws_workspaces_web,
    'xray': aws_xray,
}
