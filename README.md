
<img src="https://github.com/aws-samples/aws2tf/blob/master/aws2tf.png" width="300" alt="terra" class="center">

----

## Description

terra will import into Terraform existing AWS infrastructure, and produce the corresponding Terraform HCL files. 

`terra` will also attempt to:

* De-reference hardcoded values into their Terraform addresses.
* Find dependent resources and import them.
* Where possible, remove region and account references and replace with Terraform data values.


Finally terra runs a `terraform plan` command and there should hopefully be no subsequent additions or deletions reported by the terraform plan command as all the appropriate terraform configuration files will have automatically been created.

## Recent Improvements

### Code Optimization (December 2024)

The codebase has been significantly optimized:

* **86.5% code reduction** in resource handlers (1,265 boilerplate functions eliminated)
* **100% coverage** of Terraform AWS provider (1,612 resources supported)
* **Handler system** with `__getattr__` for automatic default handling
* **Base handler utilities** for common transformation patterns
* **Maintained file organization** - 201 service-specific files preserved

See `src/terra/patches/README.md` for details on the handler system.

### Extended Resource Support

* **aws_dict_extended.py** - Complete mapping of all 1,582 Terraform AWS resources
* **177 new resources added** including latest AWS services
* **Proper boto3 API mappings** for all resources

See `src/terra/.automation/` for tools and documentation.
## Project layout
```
src/terra/
  main.py      entry point (the `terra` command)
  core/        shared state and utilities (context, common, manifest, errors, file_ops, timer)
  aws/         credentials, resource lists, stacks, boto3 dispatch, module registry
  terraform/   terraform runner, import writer, command runner, fixtf, dependencies
  queries/     per-service boto3 query modules (aws_*.py)
  patches/     per-service Terraform post-processing handlers (fixtf_*.py)
```
## Requirements & Prerequisites

+ MacOS or Linux 
+ Python3 (v3.12.0+)
+ uv (https://docs.astral.sh/uv/) - manages the Python version and dependencies (boto3 1.42.16 or later) from `pyproject.toml`.
+ AWS cli (v2) **version 2.31.4 or higher** needs to be installed and you need a login with at least "Read" privileges.
+ Terraform **version v1.12.0** or higher needs to be installed. (recommend you avoid early point releases eg. 1.9.0/1.9.1)
+ jq **version 1.6 or higher**

## Optional but recommended

+ pyenv - to help manage Python versions and environments (https://github.com/pyenv/pyenv)
+ tfenv - - to help manage multiple Terraform versions (https://github.com/tfutils/tfenv)
+ trivy **version 0.67.0 or later**  (https://aquasecurity.github.io/trivy/v0.54/)


(*This tool is currently developed/tested using Python 3.13.7 on macOS 15.7*)

----

## Quickstart guide to using the tool

Running the tool in your local shell (bash) required these steps:
1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/).
2. Install terra from the private GitLab repository (requires SSH access to the repo):
```bash
uv tool install git+ssh://git@<gitlab-host>/<group>/terra.git@v0.1.0
```
   Replace `v0.1.0` with the release tag you want. To update later, reinstall with the new tag:
   `uv tool install --force git+ssh://git@<gitlab-host>/<group>/terra.git@<new-tag>`
3. Login to the AWS cli (`aws configure` or `aws login`).
4. Run the tool: `terra -h` (see usage guide below). Run it from an empty working directory, output is written to `generated/`.

### Development setup
```bash
git clone git@<gitlab-host>:<group>/terra.git
cd terra
uv sync
uv run terra -h
```
-----

## Usage Guide

### Interactive mode
Running `terra` with no arguments in a terminal opens a guided flow (built with [rich](https://github.com/Textualize/rich) and [questionary](https://github.com/tmbo/questionary)):
1. Checks dependencies (Terraform, AWS CLI, jq, trivy).
2. Validates the session with STS `GetCallerIdentity` (same as `aws sts get-caller-identity`), using `AWS_PROFILE` / `AWS_ACCESS_KEY_ID...` from your environment. If it fails you can pick another profile from `~/.aws/config`.
3. Asks which regions to import. The importer handles one region per run, so several regions run one after another, each in `generated/tf-<account>-<region>/`.
4. Asks for services (`vpc`, `ec2`, `s3`...) by category, by typing the codes, or everything.
5. Optionally sets the advanced flags (`-m`, `-s`, `-f`, `-e`, `-dnet`...), shows the equivalent commands and runs them.

If a chosen region has an unfinished run (`terra.json` not `completed`), the wizard shows the stage it reached and asks whether to resume it, start over or skip the region. When every region is resumed it does not ask for services or options: they come from the interrupted run.

Any invocation with arguments (`terra -t vpc -r eu-west-1`, `terra -h`...) or from a non-interactive shell goes straight to the importer, unchanged. Stack imports (`-t stack -i`), single resources (`-i`) and `--resume-from` are only available that way.

### Log output
Console output and `terra.log` use one format (`src/terra/core/logfmt.py`): stages as `▶ [n/10]` headers, ✔ / ▲ / ✖ icons by level, and every `exit NNN` marker explained in a sentence (what happened and what to do). Known messages are rewritten in Spanish through the `RULES` and `EXIT_CODES` tables in that file; a message not listed there is shown unchanged, so supporting a new one is one line in `RULES`. `terra.log` adds a timestamp and level per line and never contains colour codes.

### Help options

To see the command line help use:

```bash
terra -h
```

or for more extensive help:

```bash
terra -l
```

### The First Run

To generate the terraform files for all the VPC's in your account/region:

```bash
terra -t vpc
```

or for a specific VPC:

```bash
terra -t aws_vpc -i vpc-xxxxxxxxxx
```

You can also instead of using predefined types use the direct Terraform resource names:

```bash
terra -t aws_sagemaker_domain
```

You can also combine type requests by using a comma delimited list:

```bash
terra -t vpc,efs,aws_sagemaker_domain
```

By default terra generates a separate aws_xxxx.tf file for every resource it finds, if you would prefer to have them all merged into a single file (main.tf)
use the -s option:

```bash
terra -t vpc -s
```

### Adding (merging) resources:

Now you can add whatever resources you want by using the -m (merge) flag:

To add all ECS resources:

```bash
terra -t ecs -m
```

You can see all the supported types (-t [type]) by using -l (long help) option: `terra -l`

You can also import just a specific resource by passing it's AWS resource name, in this example all the existing resources and the newly merged resources will be put into a single (main.tf) file as the -s option is included:

```bash
terra -t eks -i my-cluster-name -m -s
```

or for a specific domain:

```bash
terra -t aws_sagemaker_domain -i d-xxxxxxxxx -m 
```

Add a specific S3 bucket:

```bash
terra -t aws_s3_bucket -i my_bucket_name -m
```


### Importing from a deployed stack

Often Organisations (and AWS blogs/workshops) deploy resources for use using a stack.

terra can convert these to terraform for you using the stack type with the -i [stack name] option

```bash
terra -t stack -i <stack name>
```

Note: stack cannot be combined with other types in the same -t list.


### Getting everything in an account

Finally you can scan everything in your account by simply running:

```bash
terra
```

But this is **Not recommended** as this will take quite some time to complete!

You can also try the experimental fast mode which uses multi threading to speed things up:

```bash
terra -f
```

## Advanced Options

### Overriding the Terraform version

You can override the default Terraform provider version used by using the -tv flag

```bash
terra -t vpc -tv 5.86.0
```

You need to ensure the provider version you specify is valid, as (currently) the version is just passed straight through without any validation checks 


### Importing EC2 instances by tag

You can import EC2 instances selectively by using the -ec2tag option

```bash
terra -t aws_instance -ec2tag "project:my value"
```

The above will only import instances that have a tag key/value pair of "project" and a value of "my value"


### Using Terraform data resources


These flags will cause terra to use data sources (rather than resources) for certain types - useful for enterprises where for example networking components are provided by a different team, the available flags are:

* -dnet:  uses Terraform data sources for aws_vpc, aws_subnet
* -dsgs:  uses Terraform data sources for aws_security_group
* -dkms:  uses Terraform data sources for aws_kms_key
* -dkey:  uses Terraform data sources for aws_key_pair

Please raise an issue if you'd like to see this expanded to other types.


### Excluding resources

Exclude resource types (comma delimited list) from an import:

```bash
terra -t vpc -e aws_security_group
```

Skip any resource whose name contains a given string:

```bash
terra -t vpc -sn test
```


### Other useful flags

* -w / --warn:      show warning messages
* --status:         show STATUS messages every 20 seconds
* -v / --validate:  validate and exit
* -a / --accept:    accept expected plan changes
* --resume:         continue an interrupted run from its last checkpoint
* --resume-from N:  continue forcing stage N (2-7)
* --log-streams:    also import CloudWatch log streams (skipped by default)
* --terragrunt:     also write the result as Terragrunt units by service layer

### CloudWatch log streams

Log streams are not imported unless `--log-streams` is given or `-t aws_cloudwatch_log_stream` is asked for. They are ephemeral (Lambda and ECS create one per container), there can be thousands per log group, and they rarely belong in IaC. A reference to a stream ARN (e.g. in an IAM policy) stays as the literal ARN; its log group is still imported.

### Terragrunt layout by service layer

On large accounts a single state makes every later `terraform plan` refresh everything. With `--terragrunt`, after a successful import terra also writes `generated/tg-<account>-<region>/` with one Terragrunt unit per layer: `networking, security, storage, data, containers, compute, analytics, machinelearning, integrations, development` (empty ones are skipped). Each type goes to the unit of its AWS service (`src/terra/aws/units.py`).

* A reference to a resource in another unit becomes a variable fed by a `dependency` block; the producing unit exports it in `outputs.tf`. Mock outputs carry the real imported values, so `plan` works before the producer is applied.
* Terragrunt does not allow dependency cycles: unit edges are kept heaviest first, and the references of an edge that would close a cycle are written as their literal value from the state. `README.md` in the layout lists both kinds.
* Each unit has its own `imports.tf`, so `terragrunt run --all apply` imports every unit into its own state. `root.hcl` uses a local backend; replace it with the commented S3 block for a shared one.
* Before finishing, terra splits the flat state per unit and runs `terraform plan` on each one (in parallel): every unit must report no changes. Results go to the log and the layout's `README.md`; the flat workspace is left as it was.

For a run that already completed, `terra --resume --terragrunt -r <region>` writes only the layout, without repeating the import.

#### Using the layout

Each unit is an independent Terraform project with its own state; Terragrunt adds the shared provider/backend (`root.hcl`), the `dependency` wiring between units and `run --all`, which applies units in dependency order (independent ones in parallel). The layout's `README.md` explains the structure and lists the apply order, the literal references and the local check for that account.

```bash
cd generated/tg-<account>-<region>
terragrunt run --all plan     # first time: import blocks only, no changes expected
terragrunt run --all apply    # imports every unit into its own state; nothing changes in AWS
cd compute && terragrunt plan # day to day: work on one unit, only its resources are refreshed
```

Before the first apply:

1. **Pick the state backend.** `root.hcl` uses a local backend (`.state/<unit>/terraform.tfstate`). For team use, uncomment the S3 `remote_state` block first, so states never need migrating.
2. **Permissions.** The import apply only reads AWS and writes state: a read-only role is enough with the local backend; S3 needs write access to the bucket.
3. **One source of truth.** The flat workspace (`generated/tf-…`) has its own state with everything; stop using it once the layout is adopted.

Afterwards the `imports.tf` files are no-ops and can be deleted. When a producing unit's outputs change, apply the units that depend on it too (or `terragrunt run --all apply`). References written as literals (to break a cycle) do not follow changes to their resource: update them by hand if that resource is replaced.

### Resuming an interrupted run

On large accounts a run can take hours. If it stops (network, expired credentials, Ctrl-C, a bug, any `exit NNN`), fix the cause and run:

```bash
terra --resume -r eu-west-1
```

It reuses the region's workspace (`generated/tf-<account>-<region>/`), the original arguments (saved in `terra.json`; flags given now win) and the engine state saved in `terra-lists.pkl` / `terra-state.pkl`, and continues where it stopped:

| Stopped in | Resumes |
|---|---|
| Stage 2 | Stage 2 again |
| Stage 3 | only the resource types not fetched yet |
| Stage 4 | pending known dependencies; skips `terraform plan` if it already ran |
| Stages 5-6 | the dependency loop it was in, after its plan if that already ran |
| Stages 7-10 | Stage 7 (the plan of a failed apply is stale); resources already in state count as imported |

After fixing a bug in a `fixtf_*.py` handler, `terra --resume-from 4 -r <region>` re-applies the fixes to the terraform-generated config saved in `imported/*.out`, without querying AWS or planning again. `--resume-from 3` fetches every type again (existing `import__*.tf` files are kept), `--resume-from 7` only retries the plan and import. Without `-r` the newest `generated/tf-*` is resumed. The AWS account must be the workspace's.

----------


## Reporting Errors

You may come across some kind of error as trying to test everyone's AWS combinations in advance isn't possible.

**If you happen to find one of these errors please open an issue [here](https://github.com/aws-samples/aws2tf/issues) and paste in the error and it will get fixed.**

For stacks (-t stack option) look for these two files in the generated/tf* directory - and paste their contents into the issue:

* stack-unprocessed.err
* stack-null.err

---

## Testing

terra includes a comprehensive test suite with 267 tests covering all critical functionality.

### Running Tests

```bash
# Install test dependencies
pip install -r requirements-test.txt

# Run all tests
pytest

# Run with coverage report
pytest --cov=src/terra --cov=terra --cov-report=html

# Run specific test categories
pytest tests/unit/              # Unit tests only
pytest tests/integration/       # Integration tests only
pytest -m performance          # Performance tests only
```

### Test Coverage

- **267 tests** covering input validation, file operations, resource discovery, and more
- **96% coverage** for context.py
- **91% coverage** for build_lists.py
- **25% overall coverage** with focus on critical code paths

See [tests/README.md](tests/README.md) for detailed testing documentation.

---

## Running terra as a container

See the instructions [here](https://github.com/aws-samples/aws2tf/blob/master/README-docker.md)

Note you do not need to clone this repo if you want to run terra as a container

---

## Supported Resources

### Supported Stack Resources (subject to ongoing testing)

see [here](https://github.com/aws-samples/aws2tf/blob/master/Stack-Resources.md) for a list

### Supported Terraform Resources (subject to ongoing testing)

see [here](https://github.com/aws-samples/aws2tf/blob/master/Terraform-Resources.md) for a list

----

### Terraform State

terra maintains state in its own local directory:

generated/tf.<account-number>.<region>/

When using cumulative mode this same state file is used / added to.

It is not possible at this time to use your own state location (eg. on s3)


----

**October  2024**

*The python version of this tool `terra` has now superseded the old bash script version.*
*You can still find and use the old version in the bash-version branch`*

```bash
git clone -b bash-version https://github.com/aws-samples/aws2tf.git
``` 


