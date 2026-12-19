#!/usr/bin/env python3

import atexit
import boto3
import signal
import argparse
import glob
import os
import sys
import shutil
import datetime
import concurrent.futures
from typing import List, Dict
import io
from concurrent.futures import ThreadPoolExecutor
import logging
from tqdm import tqdm


# ---------------------------------------------------------------------------
# boto3 client cache.
# The resource getters call boto3.client() ~435 places, thousands of times
# across threads. Each client owns a urllib3 connection pool (sockets = file
# descriptors); creating them per-call leaks FDs faster than GC reclaims them,
# eventually causing "[Errno 24] Too many open files" and, once sockets are
# exhausted, DNS NameResolutionError / throttling cascades. boto3 clients are
# thread-safe and intended to be reused, so cache one per (service, region).
# ---------------------------------------------------------------------------
import threading as _threading
_boto3_client_cache = {}
_boto3_client_cache_lock = _threading.Lock()
_orig_boto3_client = boto3.client

def _cached_boto3_client(service_name, *args, **kwargs):
    # Cache by (service, region). terra passes a uniform Config(retries=...) to
    # most calls (incl. the generic call_boto3 path), so we must reuse those too -
    # honor whatever kwargs (config/endpoint/region) the FIRST call used. Only
    # positional args (not used by terra) bypass the cache.
    if args:
        return _orig_boto3_client(service_name, *args, **kwargs)
    key = (service_name, kwargs.get("region_name"), kwargs.get("endpoint_url"))
    c = _boto3_client_cache.get(key)
    if c is None:
        with _boto3_client_cache_lock:
            c = _boto3_client_cache.get(key)
            if c is None:
                c = _orig_boto3_client(service_name, **kwargs)
                _boto3_client_cache[key] = c
    return c

# Configure logging
class _TqdmLoggingHandler(logging.Handler):
    """Console log handler that writes via tqdm.write so log lines don't get
    interleaved with / overwritten by active tqdm progress bars."""
    def emit(self, record):
        try:
            msg = self.format(record)
            if msg:  # the formatter returns "" for records it drops
                tqdm.write(msg)
        except Exception:
            self.handleError(record)


def setup_logging(debug=False, log_file='terra.log'):
    """Setup logging configuration for terra with console and file output."""
    level = logging.DEBUG if debug else logging.INFO

    from terra.core.logfmt import ConsoleFormatter, FileFormatter, QuietFileHandler

    # Get logger and configure
    logger = logging.getLogger('terra')
    logger.setLevel(level)
    logger.handlers.clear()

    # Console handler (tqdm-aware to avoid clobbering progress bars)
    console_handler = _TqdmLoggingHandler()
    console_handler.setFormatter(ConsoleFormatter())
    logger.addHandler(console_handler)
    
    # File handler with secure permissions (Security Fix #7)
    # Create log file with restricted permissions (0o600 = rw-------)
    # This prevents other users from reading potentially sensitive log data
    if os.path.exists(log_file):
        os.chmod(log_file, 0o600)
    
    file_handler = QuietFileHandler(log_file, mode='w')
    file_handler.setFormatter(FileFormatter())
    logger.addHandler(file_handler)
    
    # Set secure permissions on the log file after creation
    try:
        os.chmod(log_file, 0o600)
    except Exception:
        pass  # Ignore if we can't set permissions
    
    return logger

# Initialize logger (will be reconfigured after args parsing)
log = setup_logging()
#from queries import aws_s3
from terra.core import common
from terra.aws import resources
from terra.core import context
from terra.core import manifest
from terra.core import checkpoint
# Note: timed_interrupt imported later after validation to avoid orphaned threads

from terra.aws import stacks
from terra.core import missing_refs
from terra.patches import aws_dict
from terra.aws.build_lists import build_lists, build_secondary_lists

# Stages --resume can start from. 8-10 always restart at 7: a failed apply leaves a stale tfplan.
RESUME_FIRST = 2
RESUME_LAST = 7



def extra_help():
    # Import here since it's needed for this function
    from terra.core import timed_interrupt
    
    log.info("\nExtra help\n")
    log.info("Type codes supported - terra -t [type code]:\n")
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'aws', 'resources.py'), 'r') as f:
        for line in f.readlines():
            line3=""
            if "#" in line:  line3=line.split("#")[1].strip()
            line=line.strip().split(":")[0]
            if "type ==" in line and "aws_" not in line:
                line=line.split("==")[-1].strip().strip("'").strip('"')
                if line3 != "": 
                    if len(line) < 3:
                        log.info("terra  -t "+line+"     \t\t\t"+str(line3))
                    elif len(line) > 10:
                        log.info("terra  -t "+line+"     \t"+str(line3))
                    else:
                        log.info("terra  -t "+line+"     \t\t"+str(line3))
                else:
                    log.info("terra  -t "+line)
    log.info("\nOr instead of the above type codes use the terraform type eg:\n\nterra -t aws_vpc\n")
    log.info("\nTo get a deployed stack set:\n\nterra -t stack -i stackname\n")               
    log.info("exit 001")
    timed_interrupt.stop_timer()
    exit()


def process_file_operations(files: List[str], output_file: str) -> None:
    """Efficiently process multiple files into a single output file."""
    with open(output_file, 'w') as outfile:
        timestamp = datetime.datetime.now().strftime("%d-%m-%Y %H:%M:%S")
        outfile.write(f"# Generated by terra on: {timestamp}\n\n")
        
        # Use a buffer to reduce I/O operations
        buffer = io.StringIO()
        for tf_file in sorted(files):
            if context.debug:
                buffer.write(f"# Source: {tf_file}\n")
            with open(tf_file, 'r') as infile:
                buffer.write(infile.read())
            buffer.write('\n\n')
        
        outfile.write(buffer.getvalue())  


def apl_threaded(rn):
    client = boto3.client('iam') 
    response=[]
    
    try:
        response=client.list_attached_role_policies(RoleName=rn)
    except Exception as e:  
        log.error(f"{e=}")
    #log.debug(str(response)+"\n")
    if response['AttachedPolicies'] == []: 
        context.attached_role_policies_list[rn]=False
    #else:
    #    context.attached_role_policies_list[rn]=response['AttachedPolicies']


def dd_threaded(ti):
    if not context.rproc[ti]:
        i = ti.split(".")[0]
        id = ti.split(".", 1)[1]
        log.debug("DD calling getresource with type="+i+" id="+str(id))
        context.tracking_message="Stage 5 of 10, Processing Dependancy, "+str(i)+" "+str(id)
        common.call_resource(i, id)

    return


def kd_threaded(ti):
    if not context.rdep[ti]:
        i = ti.split(".")[0]
        id = ti.split(".", 1)[1]
        log.debug("type="+i+" id="+str(id))
        common.call_resource(i, id)
        context.rdep[ti] = True
    return


# Security Fix #4 & #6: Input validation functions
def validate_region(region: str) -> str:
    """
    Validate AWS region format.
    
    Args:
        region: AWS region string
        
    Returns:
        Validated region string
        
    Raises:
        ValueError: If region format is invalid
    """
    import re
    # AWS region format: 2 letters, dash, direction, dash, 1-2 digits
    # Examples: us-east-1, eu-west-2, ap-southeast-1
    if not re.match(r'^[a-z]{2}-[a-z]+-\d{1,2}$', region):
        raise ValueError(f"Invalid AWS region format: {region}")
    return region


def validate_profile(profile: str) -> str:
    """
    Validate AWS profile name.
    
    Args:
        profile: AWS profile name
        
    Returns:
        Validated profile string
        
    Raises:
        ValueError: If profile contains invalid characters
    """
    import re
    # Profile names should be alphanumeric with hyphens and underscores
    if not re.match(r'^[a-zA-Z0-9_-]+$', profile):
        raise ValueError(f"Invalid AWS profile name: {profile}")
    return profile


def validate_resource_type(resource_type: str) -> str:
    """
    Validate Terraform resource type format.
    
    Args:
        resource_type: Terraform resource type (e.g., aws_vpc, aws_s3_bucket)
        
    Returns:
        Validated resource type
        
    Raises:
        ValueError: If resource type format is invalid
    """
    import re
    # Resource types should be alphanumeric with underscores
    # Can be comma-separated list
    if ',' in resource_type:
        types = resource_type.split(',')
        for t in types:
            validate_resource_type(t.strip())
        return resource_type
    
    # Single resource type validation
    if not re.match(r'^[a-z][a-z0-9_]*$', resource_type):
        raise ValueError(f"Invalid resource type format: {resource_type}")
    
    return resource_type


def validate_resource_id(resource_id: str, resource_type: str = None) -> str:
    """
    Validate AWS resource ID format.
    
    Args:
        resource_id: AWS resource ID
        resource_type: Optional resource type for specific validation
        
    Returns:
        Validated resource ID
        
    Raises:
        ValueError: If resource ID contains dangerous characters
    """
    import re
    
    # Check for path traversal attempts
    if '..' in resource_id:
        raise ValueError(f"Path traversal detected in resource ID: {resource_id}")
    
    # Check for shell metacharacters that could be dangerous
    dangerous_chars = [';', '|', '&', '$', '`', '\n', '\r']
    for char in dangerous_chars:
        if char in resource_id:
            raise ValueError(f"Invalid character '{char}' in resource ID: {resource_id}")
    
    # AWS resource IDs typically contain: alphanumeric, hyphens, underscores, colons, slashes, dots
    # ARNs can contain: arn:aws:service:region:account:resource
    if not re.match(r'^[a-zA-Z0-9:/_.\-*]+$', resource_id):
        raise ValueError(f"Invalid characters in resource ID: {resource_id}")
    
    return resource_id


def validate_ec2_tag(tag: str) -> tuple:
    """
    Validate EC2 tag format (key:value).
    
    Args:
        tag: Tag string in format "key:value"
        
    Returns:
        Tuple of (key, value)
        
    Raises:
        ValueError: If tag format is invalid
    """
    if ':' not in tag:
        raise ValueError(f"Invalid tag format: {tag}. Expected 'key:value'")
    
    parts = tag.split(':', 1)
    if len(parts) != 2:
        raise ValueError(f"Invalid tag format: {tag}. Expected 'key:value'")
    
    key, value = parts
    
    if not key or not value:
        raise ValueError(f"Tag key and value cannot be empty: {tag}")
    
    # AWS tag keys and values have specific character restrictions
    import re
    if not re.match(r'^[a-zA-Z0-9+\-=._:/@\s]+$', key):
        raise ValueError(f"Invalid characters in tag key: {key}")
    
    if not re.match(r'^[a-zA-Z0-9+\-=._:/@\s]+$', value):
        raise ValueError(f"Invalid characters in tag value: {value}")
    
    return (key, value)


def validate_terraform_version(version: str) -> str:
    """
    Validate Terraform provider version format.
    
    Args:
        version: Version string (e.g., "6.20.0")
        
    Returns:
        Validated version string
        
    Raises:
        ValueError: If version format is invalid
    """
    import re
    # Version format: major.minor.patch
    if not re.match(r'^\d+\.\d+\.\d+$', version):
        raise ValueError(f"Invalid version format: {version}. Expected X.Y.Z")
    
    return version


def validate_exclude_list(exclude: str) -> list:
    """
    Validate and parse exclude list.
    
    Args:
        exclude: Comma-separated list of resource types to exclude
        
    Returns:
        List of validated resource types
        
    Raises:
        ValueError: If any resource type is invalid
    """
    if not exclude:
        return []
    
    types = [t.strip() for t in exclude.split(',')]
    validated = []
    
    for t in types:
        validated.append(validate_resource_type(t))
    
    return validated


def parse_and_validate_arguments():
    """
    Parse command line arguments and validate inputs.
    
    Returns:
        Parsed arguments object
    """
    argParser = argparse.ArgumentParser()
    argParser.add_argument("-l", "--list",help="List extra help information" , action='store_true')
    argParser.add_argument("-t", "--type", help="resource type aws_s3, ec2 aws_vpc etc")
    argParser.add_argument("-i", "--id", help="resource id")
    argParser.add_argument("-r", "--region", help="region")
    argParser.add_argument("-p", "--profile", help="profile")
    argParser.add_argument("-m", "--merge", help="merge", action='store_true')
    argParser.add_argument("-d", "--debug", help="debug", action='store_true')
    argParser.add_argument("-s", "--singlefile", help="only a single file main.tf is produced", action='store_true')
    argParser.add_argument("-f", "--fast", help="fast multi-threaded mode", action='store_true')
    argParser.add_argument("-v", "--validate", help="validate and exit", action='store_true')
    argParser.add_argument("-w", "--warn", help="show warning messages", action='store_true')
    argParser.add_argument("--status", help="show STATUS messages every 20 seconds", action='store_true')
    argParser.add_argument("-a", "--accept", help="expected plan changes accepted", action='store_true')
    argParser.add_argument("-e", "--exclude", help="resource types to exclude")
    argParser.add_argument("-ec2tag", "--ec2tag", help="ec2 key:value pair to import")
    argParser.add_argument("-dnet", "--datanet", help="write data statements for aws_vpc, aws_subnet",action='store_true')
    argParser.add_argument("-dsgs", "--datasgs", help="write data statements for aws_security_groups",action='store_true')
    argParser.add_argument("-dkms", "--datakms", help="write data statements for aws_kms_key",action='store_true')
    argParser.add_argument("-dkey", "--datakey", help="write data statements for aws_key_pair",action='store_true')
    argParser.add_argument("-b3", "--boto3error", help="exit on boto3 api error (for debugging)", action='store_true')
    argParser.add_argument("-tv", "--tv", help="Specify version of Terraform AWS provider default = "+context.tfver)
    argParser.add_argument("-d5", "--debug5", help="debug5 special debug flag", action='store_true')
    argParser.add_argument("-sn", "--skipname", help="skip any resource containing this string")
    argParser.add_argument("--log-streams", dest="log_streams", help="also import CloudWatch log streams (ephemeral; skipped by default)", action='store_true')
    argParser.add_argument("--terragrunt", help="also write the result as Terragrunt units by service layer (generated/tg-<account>-<region>)", action='store_true')
    argParser.add_argument("--resume", help="resume an interrupted run from its last checkpoint (use -r to pick the region's workspace)", action='store_true')
    argParser.add_argument("--resume-from", dest="resume_from", type=int, choices=range(RESUME_FIRST, RESUME_LAST + 1),
                           metavar="N", help="resume forcing stage N (2-7); 4 re-applies the fixes to the stored terraform config")

    try:
        args = argParser.parse_args()
    except SystemExit as e:
        exit()
    
    # Security Fix #4 & #6: Validate CLI arguments
    try:
        if args.region:
            args.region = validate_region(args.region)
        if args.profile:
            args.profile = validate_profile(args.profile)
        if args.type:
            args.type = validate_resource_type(args.type)
        if args.id:
            args.id = validate_resource_id(args.id)
        if args.exclude:
            validate_exclude_list(args.exclude)
        if args.tv:
            args.tv = validate_terraform_version(args.tv)
    except ValueError as e:
        log.error(f"ERROR: Invalid input - {e}")
        log.info("exit 001")
        exit(1)

    if args.resume_from is not None:
        args.resume = True

    return args


def setup_environment_and_context(args):
    """
    Setup environment, validate tools, configure context.
    
    Args:
        args: Parsed command line arguments
        
    Returns:
        tuple: (region, type, id)
    """
    global log
    
    # Import and initialize timer after validation
    from terra.core import timed_interrupt
    timed_interrupt.initialize_timer(increment=20)
    
    common.check_python_version()
    signal.signal(signal.SIGINT, common.ctrl_c_handler)
    
    # Check terraform is installed
    path = shutil.which("terraform")
    if path is None:
        log.error("no executable found for command 'terraform'")
        log.info("exit 002")
        timed_interrupt.stop_timer()
        exit()
    
    # Setup profile - respect AWS_PROFILE env var when -p is not passed
    if args.profile:
        context.profile = args.profile
    elif os.environ.get('AWS_PROFILE'):
        context.profile = os.environ['AWS_PROFILE']
    
    # Detect and validate AWS credentials
    info = common.detect_aws_credentials(context.profile)
    context.credtype = info['credential_type']
    context.sso = info['is_sso']
    log.info("Credentials Type = %s", context.credtype)
    log.info("Is SSO login = %s", info['is_sso'])
    
    if context.credtype == "unknown":
        log.error("could not find valid login creds")
        common.print_credentials_info(context.profile)
        timed_interrupt.stop_timer()
        exit()
    
    # Check and validate terraform version
    if args.tv:
        context.tfver = args.tv
    
    tv = check_terraform_version(timed_interrupt)
    log.info("Terraform version: %s AWS provider version: %s", tv, context.tfver)
    
    # Setup context flags
    context.expected = args.accept
    context.merge = args.merge
    
    if args.list:
        extra_help()
    
    if args.fast:
        context.fast = True
    if args.debug:
        context.debug = True
        context.fast = False
        log = setup_logging(debug=True)
    if args.debug5:
        context.debug5 = True
        context.fast = False
    if args.warn:
        context.warnings = True
    if args.status:
        context.show_status = True
    
    # Validate EC2 tag if provided
    if args.ec2tag:
        try:
            context.ec2tagk, context.ec2tagv = validate_ec2_tag(args.ec2tag)
            context.ec2tag = args.ec2tag
        except ValueError as e:
            log.error(f"ERROR: {e}")
            log.info("exit 005")
            timed_interrupt.stop_timer()
            exit()
    # add a skip string to skip resources
    if args.skipname:
        context.skipname = args.skipname
    
    # Setup data source flags
    if args.validate:
        context.validate = True
    if args.datanet:
        context.dnet = True
    if args.datasgs:
        context.dsgs = True
    if args.datakms:
        context.dkms = True
    if args.datakey:
        context.dkey = True
    
    # Determine resource type
    if args.type is None or args.type == "":
        log.info("type is recommended eg:  -t aws_vpc    \nsetting to all")
        type = "all"
    else:
        type = args.type
    
    # Build exclusion list
    if args.exclude is not None:
        extypes = args.exclude
        if "," in extypes:
            extypes = extypes.split(",")
        else:
            extypes = [extypes]
        context.all_extypes = []
        for i in extypes:
            context.all_extypes = context.all_extypes + resources.resource_types(i)
    else:
        context.all_extypes = []

    # Log streams are ephemeral (one per Lambda/ECS container) and bloat the state:
    # skip them unless --log-streams is given or the type was asked for explicitly.
    context.log_streams = bool(getattr(args, "log_streams", False)) or "aws_cloudwatch_log_stream" in type.split(",")
    if not context.log_streams and "aws_cloudwatch_log_stream" not in context.all_extypes:
        context.all_extypes.append("aws_cloudwatch_log_stream")
    context.terragrunt = bool(getattr(args, "terragrunt", False))

    # Get and validate region
    region = get_and_validate_region(args, timed_interrupt)
    
    # Setup AWS session
    setup_aws_session(args, region, timed_interrupt)
    
    # Get AWS account
    get_aws_account(timed_interrupt)
    
    log.info('Using region: '+region + ' account: ' + context.acc+ " profile: "+context.profile+"\n")
    
    return region, type, args.id


def check_terraform_version(timed_interrupt):
    """
    Check terraform version meets minimum requirements.
    
    Returns:
        str: Terraform version
    """
    com = "terraform version"
    rout = common.rc(com)
    tvr = rout.stdout.decode().rstrip()
    
    if "." not in tvr:
        log.error("Unexpected Terraform version "+str(tvr))
        timed_interrupt.stop_timer()
        sys.exit(1)
    
    tv = str(rout.stdout.decode().rstrip()).split("rm v")[-1].split("\n")[0]
    tvmaj = int(tv.split(".")[0])
    tvmin = int(tv.split(".")[1])
    
    if tvmaj < 1:
        log.error("Terraform version is too old - please upgrade to v1.9.5 or later "+str(tv))
        timed_interrupt.stop_timer()
        sys.exit(1)
    
    if tvmaj == 1 and tvmin < 8:
        log.error("Terraform version is too old - please upgrade to v1.9.5 or later "+str(tv))
        timed_interrupt.stop_timer()
        sys.exit(1)
    
    return tv


def get_and_validate_region(args, timed_interrupt):
    """
    Get region from args or environment and validate it.
    
    Returns:
        str: Validated AWS region
    """
    if args.region is None:
        com = "aws configure get region"
        rout = common.rc(com)
        el = len(rout.stderr.decode().rstrip())
        
        if el != 0:
            log.warning("region is required eg:  -r eu-west-1  [using eu-west-1 as default]")
            region = "eu-west-1"
        else:
            region = rout.stdout.decode().rstrip()
            if len(region) == 0:
                region = os.getenv("AWS_REGION")
                if region is None:
                    region = os.getenv("AWS_DEFAULT_REGION")
                    if region is None:
                        log.error("region is required - set in AWS cli or pass with -r")
                        log.info("exit 004")
                        timed_interrupt.stop_timer()
                        exit()
            
            log.info("region set from aws cli / environment variables as "+region)
            try:
                region = validate_region(region)
            except ValueError as e:
                log.error(f"ERROR: Invalid region from environment - {e}")
                log.info("exit 004")
                timed_interrupt.stop_timer()
                exit()
    else:
        region = args.region
    
    context.region = region
    context.regionl = len(region)
    
    return region


def setup_aws_session(args, region, timed_interrupt):
    """Setup AWS boto3 session with region and profile."""
    log.debug("setting session region="+region)
    
    try:
        if args.profile is None:
            boto3.setup_default_session(region_name=region)
        else:
            boto3.setup_default_session(region_name=region, profile_name=context.profile)
        # Install the client cache now that the default session is configured,
        # so cached clients pick up the right region/profile/credentials. Reset
        # the cache in case of re-entry with a different session.
        _boto3_client_cache.clear()
        boto3.client = _cached_boto3_client
    except Exception as e:
        log.error("AWS Authorization Error: "+str(e))


def get_aws_account(timed_interrupt):
    """Get AWS account ID from STS."""
    log.debug("getting account")
    
    try:
        context.acc = boto3.client('sts').get_caller_identity().get('Account')
    except Exception as e:
        exc_type, exc_obj, exc_tb = sys.exc_info()
        exn = str(exc_type.__name__)
        
        if "ExpiredToken" in str(e):
            log.error("STS Authorization Error: ExpiredToken, exiting .....")
        elif "EndpointConnectionError" in exn:
            log.error("Failed to connect to AWS - check network connectivity, exiting .....")
        else:
            log.error(str(e))
            log.error(str(exn))
        
        timed_interrupt.stop_timer()
        exit()


def setup_workspace(args, region):
    """
    Setup workspace directories and terraform initialization.
    
    Args:
        args: Parsed arguments
        region: AWS region
    """
    # Setup paths
    context.path1 = "generated/tf-"+context.pathadd+context.acc+"-"+region
    context.path2 = context.path1+"/imported"
    context.path3 = context.path1+"/notimported"
    
    # Check for existing state
    if not os.path.isfile(context.path1+"/terraform.tfstate") and context.merge:
        log.warning("No terraform.tfstate file found in "+context.path1+" - can not merge")
        context.merge = False
        com = "rm -rf "+context.path1
        rout = common.rc(com)
    
    # Clean workspace if not merging
    if context.merge is False:
        com = "rm -rf "+context.path1
        rout = common.rc(com)
    
    # Create directories
    com = "mkdir -p "+context.path2
    rout = common.rc(com)
    com = "mkdir -p "+context.path3
    rout = common.rc(com)
    
    # Change to workspace directory
    context.cwd = os.getcwd()
    os.chdir(context.path1)
    
    # Initialize terraform
    context.tracking_message = "Stage 1 of 10, Terraform Initialise ..."
    log.info("Stage 1 of 10, Terraform Initialise ...")
    common.aws_tf(region, args)
    
    # Verify terraform initialized
    foundtf = False
    for root, dirs, files in os.walk(context.cwd+"/"+context.path1):
        if '.terraform' in dirs:
            log.info("PASSED: Terraform Initialise OK")
            foundtf = True
            break
    
    if not foundtf:
        log.error("failed to find .terraform in "+context.cwd+"/"+context.path1)
        log.error("Terraform Initialise may have failed exiting ...")
        from terra.core import timed_interrupt
        timed_interrupt.stop_timer()
        exit()


def handle_merge_mode(args):
    """
    Handle merge mode - load previously processed resources.
    
    Args:
        args: Parsed arguments
    """
    if args.merge:
        log.info("Merging "+str(context.merge))
        
        try:
            with open('pyprocessed.txt', 'r') as file:
                content = file.readlines()
            
            for line in content:
                line = line.strip()
                context.rproc[line] = True
            
            if context.debug:
                log.debug("Pre Processed:")
                log.debug(str(context.rproc))
            
            com = "rm -f main.tf"
            rout = common.rc(com)
            com = "cp imported/*.tf ."
            rout = common.rc(com)
        
        except FileNotFoundError:
            log.warning("Could not find pyprocessed.txt")
        except IOError as e:
            log.error(f"IO error occurred: {str(e)}")


def build_resource_lists_phase():
    """Build core resource lists (VPCs, subnets, S3, etc.)."""
    st1 = datetime.datetime.now()
    log.debug("build lists started at %s" % st1)
    build_lists()
    now = datetime.datetime.now()
    log.debug("build lists finished at %s" % now)
    log.debug("build lists took %s" % (now - st1))


def _stage3_pending(types):
    """The resource types Stage 3 has not fetched yet (all of them unless resuming)."""
    done = set(checkpoint.get("stage3_done_types") or ())
    if not done:
        return list(types)
    pending = [t for t in types if t not in done]
    skipped = len(types) - len(pending)
    if skipped:
        log.info("Resume: skipping %d resource types already fetched, %d left", skipped, len(pending))
    return pending


def _stage3_done(rtype):
    """Record that a resource type was fully fetched. Call from the main thread only."""
    checkpoint.add_done("stage3_done_types", rtype)
    checkpoint.save_state()


def process_resource_types(type, id):
    """
    Process requested resource types.
    
    Args:
        type: Resource type(s) to process
        id: Optional resource ID
    """
    from terra.core import timed_interrupt
    
    if type == "" or type is None:
        type = "all"
    
    log.info("---<><> "+ str(type)+" Id="+str(id)+" exclude="+str(context.all_extypes))
    context.tracking_message = "Stage 3 of 10 getting resources ..."
    log.info("Stage 3 of 10 getting resources ...")
    # Handle comma-separated types
    if "," in type:
        process_multiple_types(type, id, timed_interrupt)
    else:
        process_single_type(type, id, timed_interrupt)


def process_multiple_types(type, id, timed_interrupt):
    """Process comma-separated list of resource types."""
    if "stack" in type:
        log.error("Cannot mix stack with other types")
        log.info("exit 006")
        timed_interrupt.stop_timer()
        exit()
    
    if id is not None:
        log.error("Cannot pass id with multiple types")
        log.info("exit 007")
        timed_interrupt.stop_timer()
        exit()
    
    types = type.split(",")
    all_types = []
    
    for type1 in types:
        result = resources.resource_types(type1)
        if result is not None:
            all_types = all_types + result
        else:
            log.warning("Resource type %s not recognized", type1)
    
    for type2 in _stage3_pending(all_types):
        if type2 in aws_dict.aws_resources:
            if type2 in context.all_extypes:
                log.info("Excluding %s", type2)
                continue
            common.call_resource(type2, id)
            _stage3_done(type2)
        else:
            log.warning("Resource %s not found in aws_dict", type2)


def process_single_type(type, id, timed_interrupt):
    """Process a single resource type."""
    if type == "all" and id is not None:
        log.error("Cannot pass an id (-i) with all types")
        log.info("exit 007")
        timed_interrupt.stop_timer()
        exit()
    
    all_types = resources.resource_types(type)
    
    try:
        lall = len(all_types)
    except:
        lall = 0
    
    if all_types is None:
        log.warning("No resources found all_types=None")
    
    # Handle stack type
    if type == "stack":
        process_stack_type(id, timed_interrupt)
    
    # Handle direct terraform type
    elif type.startswith("aws_"):
        process_terraform_type(type, id)
    
    # Handle multiple types
    elif all_types is not None and lall > 1:
        process_multiple_resource_types(all_types, id)
    
    # Handle single type
    else:
        process_single_resource_type(all_types, type, id, timed_interrupt)


def process_stack_type(id, timed_interrupt):
    """Process CloudFormation stack."""
    if id is None:
        log.error("Must pass a stack name as a parameter   -i <stack name>")
        log.info("exit 008")
        timed_interrupt.stop_timer()
        exit()
    else:
        context.tracking_message = "Stage 3 of 10 getting stack " +id+" resources ..."
        context.expected = True
        stacks.get_stacks(id)


def process_terraform_type(type, id):
    """Process direct terraform resource type."""
    if type in aws_dict.aws_resources:
        if type in context.all_extypes:
            log.info("Excluding type %s", type)
        elif _stage3_pending([type]):
            common.call_resource(type, id)
            _stage3_done(type)
    else:
        log.warning("Resource %s not found in aws_dict", type)


def process_multiple_resource_types(all_types, id):
    """Process multiple resource types with progress tracking."""
    if "aws_iam" in str(all_types) and id is None:
        if checkpoint.get("stage3_secondary"):
            log.debug("INFO: Secondary lists restored from checkpoint")
        else:
            log.debug("INFO: Building secondary lists %s", id)
            build_secondary_lists(id)
            checkpoint.mark("stage3_secondary", True)
            checkpoint.save_lists()
            checkpoint.save_state(force=True)

    all_types = _stage3_pending(all_types)
    context.esttime = len(all_types)/4
    it = len(all_types)
    context.expected = True
    
    if context.fast:
        # Multi-threaded processing
        context.tracking_message = "Stage 3 of 10 getting "+str(it)+" resources multi-threaded"
        log.info(f"Stage 3 of 10, Processing {it} resource types (multi-threaded)...")
        
        with ThreadPoolExecutor(max_workers=context.cores) as executor:
            futures = {
                executor.submit(common.call_resource, i, id): i
                for i in all_types
            }
            for future in tqdm(concurrent.futures.as_completed(futures),
                              total=len(futures),
                              desc="Processing resources",
                              unit="resource",
                              disable=context.debug,leave=False):
                future.result()
                _stage3_done(futures[future])  # main thread only: safe to checkpoint
    else:
        # Single-threaded processing
        log.info(f"Processing {it} resource types...")
        ic = 0
        istart = 0
        
        for i in tqdm(all_types,
                     desc="Processing resources",
                     unit="type",
                     disable=context.debug,leave=False):
            ic = ic + 1
            if ic > it:
                break
            if ic < istart:
                continue
            
            log.debug(str(ic)+" of "+str(it) +"\t"+i)
            context.tracking_message = "Stage 3 of 10, "+ str(ic)+" of "+str(it) +" resource types \t currently getting "+i
            
            common.call_resource(i, id)
            _stage3_done(i)


def process_single_resource_type(all_types, resource_type, id, timed_interrupt):
    """Process a single resource type."""
    if all_types is not None:
        for res_type in _stage3_pending(all_types):
            if res_type in aws_dict.aws_resources:
                common.call_resource(res_type, id)  # Pass id parameter
                _stage3_done(res_type)
            else:
                log.warning("Resource %s not found in aws_dict", res_type)
    else:
        log.warning("No resources found")
        context.tracking_message = "Stage 3 of 10 no resources found exiting ..."
        log.info("exit 009")
        timed_interrupt.stop_timer()
        sys.exit(1)


def process_known_dependencies():
    """Process known dependencies (Stage 4).
    
    Iterates until no new unprocessed entries remain, so that dependencies
    added by handlers during processing are picked up in subsequent passes.
    (Fixes #166)
    """
    context.tracking_message = "Stage 4 of 10, Known Dependancies"
    log.info("Stage 4 of 10, Known Dependancies - Multi Threaded")
    
    passes = 0
    max_passes = 10  # Safety limit to prevent infinite loops
    fetched = False  # dependencies fetched in this run (so a new plan is needed)
    
    while True:
        unprocessed = [ti for ti in list(context.rdep) if not context.rdep[ti]]
        if not unprocessed:
            break
        
        passes += 1
        if passes > max_passes:
            log.warning("Stage 4: exceeded %d passes, %d entries still unprocessed — breaking",
                        max_passes, len(unprocessed))
            break
        
        log.info("Stage 4 of 10, Known Dependancies pass %d (%d entries)", passes, len(unprocessed))
        fetched = True
        checkpoint.mark("stage4_plan_done", False)
        
        if context.fast:
            context.tracking_message = "Stage 4 of 10, Known Dependancies - Multi Threaded "+str(context.cores)+" pass "+str(passes)
            with ThreadPoolExecutor(max_workers=context.cores) as executor12:
                futures2 = [
                    executor12.submit(kd_threaded, ti)
                    for ti in unprocessed
                ]
                # Wait for all futures to complete before checking for new entries
                for f in concurrent.futures.as_completed(futures2):
                    f.result()
                    checkpoint.save_state()
        else:
            for ti in unprocessed:
                if not context.rdep[ti]:
                    i = ti.split(".")[0]
                    id = ti.split(".", 1)[1]
                    log.debug("type="+i+" id="+str(id))
                    common.call_resource(i, id)
                    context.rdep[ti] = True
                    checkpoint.save_state()
    
    if checkpoint.get("stage4_plan_done") and not fetched:
        # Resuming after the plan already ran (a crash while fixing files, or --resume-from 4):
        # the generated config is on disk, only the fixes need to run again.
        log.info("Resume: Stage 4 terraform plan already done, re-applying fixes only")
    else:
        checkpoint.save_state(force=True)
        context.tracking_message = "Stage 4 of 10, Known Dependancies: terraform plan"
        common.tfplan1("Stage 4")
        checkpoint.mark("stage4_plan_done", True)
        checkpoint.save_state(force=True)
    context.tracking_message = "Stage 4 of 10, Known Dependancies: fixing tf files"
    log.info("Stage 4 of 10, Known Dependancies: fixing tf files")
    common.tfplan2()


def _move_configs_to_imported(lc):
    """Park the aws_*.tf of every import__*.tf in imported/ before the next plan regenerates them."""
    x = glob.glob("import__aws_*.tf")
    context.esttime = len(x)/4
    # Move files efficiently using shutil (10-50x faster than subprocess)
    for fil in tqdm(x, desc=f"Moving files (loop {lc})", unit="file", leave=False):
        tf = fil.split('__', 1)[1]
        try:
            shutil.move(tf, f"imported/{tf}")
        except FileNotFoundError:
            # Exact name didn't match — likely truncated differently.
            # Use a prefix glob to find the actual config file.
            prefix = tf[:200]
            matches = glob.glob(f"{prefix}*")
            matches = [m for m in matches if m.endswith('.tf')
                       and not m.startswith('import__')
                       and not m.startswith('data-')]
            for m in matches:
                try:
                    shutil.move(m, f"imported/{m}")
                except (FileNotFoundError, shutil.Error):
                    pass
        except shutil.Error:
            pass  # File already moved


def _process_detected_batch(unprocessed_deps, lc):
    """Fetch one batch of detected dependencies, checkpointing as they finish."""
    total_deps = len(unprocessed_deps)
    if total_deps == 0:
        return
    if context.fast:
        context.tracking_message = "Stage 5 of 10, Detected Dependancies: Multi Threaded "+str(context.cores)
        log.info(f"Processing {total_deps} new detected dependencies...")
        with ThreadPoolExecutor(max_workers=context.cores) as executor2:
            futures = [
                executor2.submit(dd_threaded, ti)
                for ti in unprocessed_deps
            ]
            # Show progress as dependencies are processed
            for future in tqdm(concurrent.futures.as_completed(futures),
                              total=len(futures),
                              desc="Processing detected dependencies (mt)",
                              unit="resource",
                              disable=context.debug):
                future.result()
                checkpoint.save_state()
    else:
        log.info(f"Processing {total_deps} new detected dependencies loop "+str(lc))
        for ti in tqdm(unprocessed_deps,
                      desc="Processing detected dependencies (st)",
                      unit="resource",
                      disable=context.debug,leave=False):
            i = ti.split(".")[0]
            id = ti.split(".", 1)[1]
            log.debug("DD calling getresource with type="+i+" id="+str(id))
            common.call_resource(i, id)
            checkpoint.save_state()


def process_detected_dependencies():
    """Process detected dependencies with iterative loops (Stage 5-6).

    Each loop is: fetch the pending dependencies -> terraform plan -> fix the files.
    The loop number and phase are checkpointed, so a resumed run finishes the loop it
    was in (skipping the plan if it already ran) instead of starting over.
    """
    from terra.core import timed_interrupt
    
    now = datetime.datetime.now()
    x = glob.glob("import__aws_*.tf")
    context.esttime = len(x)/4
    
    if not context.fast:
        log.debug("\nterra Detected Dependancies started at %s\n" % now)
    
    context.tracking_message = "Stage 5 of 10, Detected Dependancies: starting"
    log.info("Stage 5 of 10, Detected Dependancies: starting")

    # A loop interrupted before its fixes ran must be finished even if nothing is pending.
    lc = checkpoint.get("loop", 0)
    resume_phase = checkpoint.get("loop_phase")
    if resume_phase not in ("deps", "planned"):
        resume_phase = None
    elif lc:
        log.info("Resume: continuing dependency loop %d (%s)", lc,
                 "after its terraform plan" if resume_phase == "planned" else "before its terraform plan")

    # Check if there are detected dependencies
    detdep = resume_phase is not None
    for ti in context.rproc.keys():
        if not context.rproc[ti]:
            log.debug(str(ti))
            detdep = True
    
    if not detdep:
        log.info("No Detected Dependancies")
    manifest.stage_complete(5)
    manifest.stage_start(6, "Dependency detection loops")
    
    # Iterative dependency resolution
    olddetdepstr = ""
    detdepstr = ""
    
    while detdep:
        if resume_phase != "planned":
            if resume_phase is None:
                lc = lc + 1
            checkpoint.mark("loop", lc)
            checkpoint.mark("loop_phase", "deps")
            checkpoint.save_state(force=True)

            unprocessed_deps = [ti for ti in list(context.rproc) if not context.rproc.get(ti, True)]
            _process_detected_batch(unprocessed_deps, lc)
        
            # Dependencies that no longer exist in AWS: point their referrers at the literal id
            # before the plan runs, otherwise the config references undeclared resources.
            if context.missing_deps:
                missing_refs.unlink_missing(context.missing_deps)
        
            context.tracking_message = "Stage 6 of 10, Dependancies Detection: Loop "+str(lc)
            _move_configs_to_imported(lc)
        
            context.tracking_message = "Stage 6 of 10, Dependancies Detection: Loop "+str(lc)+" terraform plan"
            checkpoint.save_state(force=True)
            common.tfplan1("loop "+str(lc))
            checkpoint.mark("loop_phase", "planned")
            checkpoint.save_state(force=True)
        resume_phase = None
        detdep = False

        context.tracking_message = "Stage 6 of 10, Dependancies Detection: Loop "+str(lc)+" fixing tf files"
        log.info("Stage 6 of 10, Dependancies Detection: Loop "+str(lc)+" fixing tf files")
        common.tfplan2()
        checkpoint.mark("loop_phase", "fixed")
        checkpoint.save_state(force=True)
        
        # Check for remaining dependencies
        detdepstr = ""
        unprocessed = []
        for ti in context.rproc.keys():
            if not context.rproc[ti]:
                detdep = True
                detdepstr = detdepstr + str(ti) + " "
                unprocessed.append(ti)
        
        if context.debug and unprocessed:
            log.debug(f"Unprocessed dependencies: {len(unprocessed)}")
        
        context.tracking_message = "Stage 6 of 10, Completed "+str(lc)+" dependancy check loops"
        
        # Check for stuck dependencies (a resumed run starts with an empty history, so a
        # fix made before resuming gets one more loop to take effect)
        if olddetdepstr == detdepstr and detdepstr != "":
            context.tracking_message = "No change/progress in dependancies exiting..."
            log.error("\nERROR: No change/progress in dependancies exiting... \n")
            
            for ti in context.rproc.keys():
                if not context.rproc[ti]:
                    log.error("ERROR: Not found "+str(ti)+" - check if this resource still exists in AWS. Also check what resource is using it - grep the *.tf files in the generated/tf.* subdirectory")
                    context.tracking_message = "No change/progress in dependancies exiting..."
            
            log.info("exit 011")
            timed_interrupt.stop_timer()
            exit()
        
        olddetdepstr = detdepstr


def validate_and_import():
    """Run terraform validation and import (Stage 7-9)."""
    from terra.core import timed_interrupt
    
    common.tfplan3()
    
    # Restore data files
    com = "cp imported/data-dz*.tf ."
    rout = common.rc(com)
    
    if context.validate is False:
        now = datetime.datetime.now()
        log.info("terra wrap up started at %s" % now)
        common.wrapup()
    else:
        log.info("\nValidation only - no files written")
        log.info("exit 012")
        timed_interrupt.stop_timer()
        sys.exit(1)


def finalize_and_cleanup(args, starttime):
    """
    Finalize processing - save state, run security checks, cleanup.
    
    Args:
        args: Parsed arguments
        starttime: Start time of execution
    """
    context.tracking_message = "Stage 10 of 10, Completed"
    
    # Save processed resources
    with open("pyprocessed.txt", "a") as f:
        for i in context.rproc.keys():
            log.debug(str(i))
            f.write(i+"\n")
    
    com = "sort -u pyprocessed.txt -o pyprocessed.txt"
    rout = common.rc(com)
    
    # Run trivy security check if installed
    path = shutil.which("trivy")
    if path is not None:
        x = glob.glob("aws_*__*.tf")
        context.esttime = len(x)/4
        awsf = len(x)
        
        if awsf < 256:
            context.tracking_message = "Running trivy security check"
            log.info("\nRunning trivy security check .....")
            common.trivy_check()
        else:
            log.info("\nSkipping security check - too many files.")
            log.info("Use trivy manually if required")
    else:
        log.info("trivy not installed, skipping security check")
    
    # Check for errors
    x = glob.glob("*.err")
    awsf = len(x)
    if awsf > 0:
        err_files = ", ".join(x)
        log.warning(f"\nErrors found in {awsf} file(s): {err_files}")
        log.warning("Please review these error files and report via github issue if needed")
    
    # Handle single file mode
    if args.singlefile:
        log.info("Single file mode .....")
        tf_files = glob.glob("aws_*__*.tf")
        if not tf_files:
            log.warning("No aws_*.tf files found")
        else:
            process_file_operations(tf_files, 'main.tf')
        log.info(f"Successfully merged {len(tf_files)} files into main.tf")
        com = "mv aws_*__*.tf imported"
        rout = common.rc(com)
    
    # Security Fix #7: Secure sensitive files
    log.info("Securing sensitive files...")
    common.secure_terraform_files(context.path1)
    
    # Final summary
    context.tracking_message = "terra, Completed"
    manifest.complete(success=True)

    if context.terragrunt:
        run_terragrunt_layout()

    now = datetime.datetime.now()
    log.info("terra started at  %s" % starttime)
    log.info("terra execution time h:mm:ss :"+ str(now - starttime))
    log.info("\nTerraform files & state in sub-directory: "+ context.path1)
    
    from terra.core import timed_interrupt
    timed_interrupt.stop_timer()


def run_terragrunt_layout():
    """--terragrunt: lay the finished workspace (the current directory) out as Terragrunt units.

    Runs after the import has completed, so a failure here never fails the import:
    it is recorded in the manifest as post_terragrunt and can be retried with
    terra --resume --terragrunt.
    """
    from terra.terraform import terragrunt
    context.tracking_message = "Terragrunt layout"
    log.info("\nWriting Terragrunt layout by service layer .....")
    try:
        summary = terragrunt.build_layout(".", context.acc, context.region, workers=context.cores)
    except Exception as e:
        log.error("ERROR: Terragrunt layout failed: %s", e)
        manifest.record("post_terragrunt", {"status": "failed", "error": str(e)})
        return False
    checked = summary.get("check") or {}
    ok = all(checked.values())
    manifest.record("post_terragrunt", dict(summary, status="passed" if ok else "check_failed"))
    if summary.get("path"):
        log.info("Terragrunt units in: %s", summary["path"])
        for unit, count in summary["units"].items():
            log.info("  %-16s %d resources", unit, count)
    if checked and not ok:
        log.warning("WARNING: Terragrunt local check found differences in: %s - see README.md in the layout",
                    ", ".join(u for u, passed in checked.items() if not passed))
    return ok


# Refactored main() - broken down into logical functions
def main_new():
    """
    Main entry point for terra.
    Orchestrates the entire workflow in logical phases.
    """
    global log

    # Record start time
    starttime = datetime.datetime.now()
    log.info("terra "+context.terraver+" started at %s" % starttime)

    # Phase 1: Parse and validate arguments
    args = parse_and_validate_arguments()
    
    # --resume / --resume-from: continue an interrupted run in its workspace
    if args.resume:
        _resume(args, starttime)
        return
    
    # Phase 2: Setup environment and context
    region, type, id = setup_environment_and_context(args)
    
    # Phase 3: Setup workspace and initialize terraform
    setup_workspace(args, region)
    
    # Initialize manifest after workspace is ready
    manifest.init(context.path1, context.acc, region, args)
    checkpoint.enable()
    _install_exit_hook()
    manifest.stage_start(1, "Terraform Initialise")
    manifest.stage_complete(1)
    
    # Phase 4: Handle merge mode if enabled
    handle_merge_mode(args)

    run_stages(2, args, type, id, starttime)


def run_stages(start, args, type, id, starttime):
    """Run stages `start`..10. Every stage checkpoints, so a later --resume can pick up."""
    # Phase 5: Build core resource lists
    if start <= 2:
        manifest.stage_start(2, "Building core resource lists")
        build_resource_lists_phase()
        checkpoint.save_lists()
        checkpoint.save_state(force=True)
        manifest.stage_complete(2, {
            "vpcs": len(context.vpclist),
            "subnets": len(context.subnetlist),
            "security_groups": len(context.sglist),
            "s3_buckets": len(context.s3list),
            "lambda_functions": len(context.lambdalist),
            "iam_roles": len(context.rolelist),
        })
    
    # Phase 6: Process requested resource types
    if start <= 3:
        manifest.stage_start(3, "Getting resources")
        process_resource_types(type, id)
        checkpoint.save_state(force=True)
        import_files = glob.glob("import__*.tf")
        aws_files = glob.glob("aws_*__*.tf")
        manifest.stage_complete(3, {
            "resource_type": type,
            "resource_id": id,
            "import_files": len(import_files),
            "aws_files": len(aws_files),
        })
        manifest.update_resource_counts(
            import_files=len(import_files),
            aws_files=len(aws_files),
        )
    
    # Phase 7: Process known dependencies
    if start <= 4:
        manifest.stage_start(4, "Known dependencies")
        process_known_dependencies()
        checkpoint.save_state(force=True)
        manifest.stage_complete(4)
    
    # Phase 8: Process detected dependencies (iterative)
    if start <= 6:
        manifest.stage_start(5, "Detected dependencies")
        process_detected_dependencies()
        checkpoint.save_state(force=True)
        # Count files after dependency resolution
        import_files = glob.glob("import__*.tf") + glob.glob("imported/import__*.tf")
        aws_files = glob.glob("aws_*__*.tf") + glob.glob("imported/aws_*__*.tf")
        manifest.stage_complete(6, {
            "total_import_files": len(import_files),
            "total_aws_files": len(aws_files),
        })
        manifest.update_resource_counts(
            import_files_after_deps=len(import_files),
            aws_files_after_deps=len(aws_files),
        )
    
    # Phase 9: Validate and import
    manifest.stage_start(7, "Penultimate Terraform Plan")
    validate_and_import()
    
    # Phase 10: Finalize and cleanup
    finalize_and_cleanup(args, starttime)
    
    exit(0)


def _install_exit_hook():
    """On any early exit (exit NNN, Ctrl-C, crash) save a final checkpoint and mark the run unfinished."""
    def _on_exit():
        if manifest.get_status() == "completed":
            return
        checkpoint.save_state(force=True)
        manifest.mark_interrupted()
        if manifest.get_manifest() is not None:
            log.info("To continue from here: terra --resume -r %s", context.region)
    atexit.register(_on_exit)


def resume_start(last_completed, resume_from=None):
    """The stage a resumed run starts at.

    --resume-from N wins. Otherwise the stage after the last completed one, never
    before 2 (stage 1 only creates the workspace) and never after 7 (8-10 depend on
    the tfplan written by 7, which a failed apply leaves stale).
    """
    if resume_from is not None:
        return resume_from
    return min(max(int(last_completed or 0) + 1, RESUME_FIRST), RESUME_LAST)


def forget_progress_from(stage):
    """Drop the in-stage progress of `stage` and later ones, for --resume-from."""
    if stage <= 3:
        checkpoint.clear("stage3_done_types", "stage3_secondary", "stage4_plan_done")
    if stage <= 6:
        # stage4_plan_done survives a --resume-from 4: that is what makes it re-fix
        # the stored config without a new terraform plan.
        checkpoint.clear("loop", "loop_phase")


def prepare_refix():
    """--resume-from 4: get the terraform-generated config ready to be fixed again.

    The aws_*__*.out files can be in imported/ or still here (tfplan2's
    `mv aws_*.out imported` runs without a shell, so its glob may not expand).
    fixtf() skips any resource whose .tf already exists, so the .tf generated from
    each .out is removed (here and in imported/) to make the current handlers
    rewrite it. A .tf with no .out is kept: there is nothing to regenerate it from.
    Returns the number of .out files ready to be fixed.
    """
    for path in glob.glob("imported/aws_*__*.out"):
        try:
            shutil.move(path, os.path.basename(path))
        except (OSError, shutil.Error):
            pass
    outs = glob.glob("aws_*__*.out")
    for out in outs:
        tf = out.split(".")[0] + ".tf"   # the name fixtf() writes
        for path in (tf, os.path.join("imported", tf)):
            if os.path.isfile(path):
                os.remove(path)
    return len(outs)


def _parse_workspace_name(path):
    """generated/tf-<account>-<region> -> (account, region). The account has no "-"."""
    parts = os.path.basename(path).replace("tf-", "", 1).split("-", 1)
    return (parts[0], parts[1]) if len(parts) == 2 else (None, None)


def find_resume_workspace(region=None, account=None):
    """The workspace to resume: the region's (and account's, if known) or else the newest."""
    tf_dirs = sorted(glob.glob("generated/tf-*"), key=os.path.getmtime, reverse=True)
    tf_dirs = [d for d in tf_dirs if os.path.isdir(d)]
    if region:
        tf_dirs = [d for d in tf_dirs if _parse_workspace_name(d)[1] == region]
    if account:
        exact = [d for d in tf_dirs if _parse_workspace_name(d)[0] == account]
        tf_dirs = exact or tf_dirs
    return tf_dirs[0] if tf_dirs else None


def _caller_account(args):
    """Current AWS account, or None if it cannot be determined (no network, no creds...)."""
    try:
        profile = args.profile or os.environ.get("AWS_PROFILE")
        session = boto3.Session(profile_name=profile) if profile else boto3.Session()
        return session.client("sts").get_caller_identity().get("Account")
    except Exception:
        return None


def restore_args(args, saved):
    """Fill args from the manifest's saved arguments; flags given now on the command line win."""
    if not saved:
        return args
    for key, value in saved.items():
        current = getattr(args, key, None)
        if current in (None, False, ""):
            setattr(args, key, value)
    return args


def _resume_fail(message):
    from terra.core import timed_interrupt
    log.error(message)
    timed_interrupt.stop_timer()
    exit(1)


def _resume(args, starttime):
    """
    Continue an interrupted run in its existing workspace from the last checkpoint.

    The workspace is the one for -r <region> (and the current account) or the newest
    generated/tf-*. Arguments come from terra.json; engine state (lookup lists,
    dependency queues, in-stage progress) from the checkpoint files.
    """
    from terra.core import timed_interrupt

    account = _caller_account(args) if args.region else None
    workspace = find_resume_workspace(args.region, account)
    if not workspace:
        where = f" for region {args.region}" if args.region else ""
        _resume_fail(f"No generated/tf-* workspace found{where}. Nothing to resume.")
    log.info("Resuming in workspace: %s", workspace)

    acc, region = _parse_workspace_name(workspace)
    context.cwd = os.getcwd()
    os.chdir(workspace)

    # Load existing manifest — required for resume
    existing_manifest = manifest.load(workspace)
    if not existing_manifest:
        os.chdir(context.cwd)
        _resume_fail(f"No terra.json manifest found in {workspace} — cannot resume. "
                     "The manifest is created during a normal terra run. Re-run without --resume.")
    if not os.path.isdir(".terraform"):
        _resume_fail(f"No .terraform directory found in {workspace} — workspace not initialized")

    last_stage = manifest.get_last_completed_stage()
    start = resume_start(last_stage, args.resume_from)
    finished = manifest.get_status() == "completed" or last_stage >= 9
    log.info("Manifest found: last completed stage %d, resuming at stage %d", last_stage, start)

    # Asked for now, not inherited from the saved run (restore_args below fills from it).
    layout_only = bool(args.terragrunt) and args.resume_from is None and manifest.get_status() == "completed"

    saved_args = (existing_manifest.get("command") or {}).get("args")
    if not saved_args:
        # manifests written before every argument was stored
        command = existing_manifest.get("command") or {}
        saved_args = dict(command.get("flags") or {}, type=command.get("type"), id=command.get("id"))
    args = restore_args(args, saved_args)
    args.region = args.region or region
    args.merge = False  # merge's pre-processing already happened; its state is in the checkpoint
    merged = bool(saved_args.get("merge"))

    # Only the workspace's own location is changed back for setup: the run continues in it.
    os.chdir(context.cwd)
    region, type, id = setup_environment_and_context(args)
    if acc and context.acc != acc:
        _resume_fail(f"The current AWS account {context.acc} is not the workspace's account {acc}. "
                     "Switch credentials (-p or AWS_PROFILE) and retry.")
    context.merge = merged
    context.path1 = workspace
    context.path2 = workspace + "/imported"
    context.path3 = workspace + "/notimported"
    os.chdir(workspace)
    manifest.load(workspace)

    if layout_only:
        # The import already finished: only (re)write the Terragrunt layout.
        log.info("Run already completed: writing the Terragrunt layout only")
        run_terragrunt_layout()
        timed_interrupt.stop_timer()
        return

    lists_loaded, state_loaded = checkpoint.load()
    if start < RESUME_LAST and not state_loaded:
        _resume_fail("No checkpoint (terra-state.pkl) in this workspace: it was created by an older terra. "
                     "Use --resume-from 7 to retry the import, or re-run without --resume.")
    if args.accept:
        context.expected = True
    if args.resume_from is not None:
        forget_progress_from(start)

    checkpoint.enable()
    _install_exit_hook()
    manifest.reopen(start)

    if 2 < start < RESUME_LAST and not lists_loaded:
        log.info("Resume: core resource lists not in the checkpoint, rebuilding them")
        build_resource_lists_phase()
        checkpoint.save_lists()

    if args.resume_from == 4:
        outs = prepare_refix()
        log.info("Resume: re-applying fixes to %d generated resource files", outs)
        if not checkpoint.get("stage4_plan_done"):
            checkpoint.mark("stage4_plan_done", bool(outs))

    if finished and not glob.glob("import__*.tf"):
        # A finished run parked its import blocks in imported/; bring them back so the
        # file counts match. Resources already in state make them no-ops in the plan.
        for path in glob.glob("imported/import__*.tf"):
            shutil.copy(path, os.path.basename(path))

    if start >= RESUME_LAST:
        # Verify we have files to work with
        if not glob.glob("import__*.tf") and not glob.glob("aws_*__*.tf"):
            _resume_fail("No import__*.tf or aws_*.tf files found — nothing to resume")

    run_stages(start, args, type, id, starttime)


def main():
    """Console script entry point (installed as the `terra` command)."""
    from terra.core import timed_interrupt
    try:
        main_new()
    finally:
        # Ensure the heartbeat timer is stopped on every exit path (normal exit,
        # sys.exit, or uncaught exception) so the process never hangs the terminal.
        timed_interrupt.stop_timer()


if __name__ == '__main__':
    main()
