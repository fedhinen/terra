"""Engine checkpoints, so `--resume` can continue where a run stopped.

Two pickle files live in the workspace next to terra.json:

- terra-lists.pkl: the Stage 2 lookup lists (VPCs, subnets, roles, ...). Written once
  after they are built; they do not change afterwards.
- terra-state.pkl: the dependency queues and the in-stage progress (which resource
  types Stage 3 already fetched, the Stage 5-6 loop, ...). Written often, throttled.

Pickle keeps boto3 responses (datetimes included) exactly as they were. The files are
only ever read back from the workspace that wrote them, with 0600 permissions.

Only the main thread saves. In fast mode worker threads keep adding to rproc/rdep while
we save, so every container is copied first (dict.copy/list.copy run under the GIL).
"""
import logging
import os
import pickle
import tempfile
import time

from terra.core import context

log = logging.getLogger('terra')

LISTS_FILE = "terra-lists.pkl"
STATE_FILE = "terra-state.pkl"
FORMAT = 1
MIN_INTERVAL = 30.0  # seconds between throttled state saves

LIST_ATTRS = (
    'vpclist', 'subnetlist', 'sglist', 'ltlist', 'lambdalist', 's3list',
    'rolelist', 'policylist', 'inplist', 'bucketlist', 'tgwlist', 'gluedbs',
    'attached_role_policies_list', 'role_policies_list', 'igwlist', 'natgwlist',
    'vpcpeerlist', 'enilist', 'loggrouplist', 'athenadatabaselist', 'eventrulelist',
    'subnets', 'vpcs',
)

STATE_ATTRS = (
    'rproc', 'rdep', 'trdep',
    'processed', 'dependancies', 'missing_deps', 'types', 'badlist',
    'policies', 'policyarns', 'roles',
    'aws_subnet_resp', 'aws_route_table_resp', 'aws_kms_alias_resp',
    'aws_vpc_resp', 'aws_iam_role_resp', 'aws_instance_resp',
    'expected', 'workaround', 'pathadd',
)

# In-stage progress. Keys:
#   stage3_done_types  list of resource types whose call_resource finished
#   stage3_secondary   build_secondary_lists already ran (its lists are in LISTS_FILE)
#   stage4_plan_done   Stage 4 terraform plan already ran
#   loop, loop_phase   Stage 5-6 loop number and phase: "deps" | "planned" | "fixed"
_progress = {}
_last_save = 0.0
_enabled = False  # set once the workspace exists, so nothing is written elsewhere


def enable():
    """Start writing checkpoints (call once we are inside the workspace)."""
    global _enabled
    _enabled = True


def enabled():
    return _enabled


def reset():
    """Forget the in-memory progress and stop writing (used by tests)."""
    global _progress, _last_save, _enabled
    _progress = {}
    _last_save = 0.0
    _enabled = False


def _copy(value):
    copier = getattr(value, "copy", None)
    return copier() if callable(copier) else value


def _atomic_dump(path, payload):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".pkl", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            pickle.dump(payload, f, protocol=pickle.HIGHEST_PROTOCOL)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read(path):
    try:
        with open(path, "rb") as f:
            payload = pickle.load(f)
    except FileNotFoundError:
        return None
    except Exception as exc:  # truncated or from an incompatible version
        log.warning("Could not read checkpoint %s: %s", path, exc)
        return None
    if not isinstance(payload, dict) or payload.get("format") != FORMAT:
        log.warning("Ignoring checkpoint %s: unknown format", path)
        return None
    return payload


# -- progress ----------------------------------------------------------------
def progress():
    return _progress


def get(key, default=None):
    return _progress.get(key, default)


def mark(key, value):
    _progress[key] = value


def add_done(key, item):
    done = _progress.setdefault(key, [])
    if item not in done:
        done.append(item)


def clear(*keys):
    for key in keys:
        _progress.pop(key, None)


# -- save / load --------------------------------------------------------------
def save_lists():
    if not _enabled:
        return
    data = {name: _copy(getattr(context, name)) for name in LIST_ATTRS}
    try:
        _atomic_dump(LISTS_FILE, {"format": FORMAT, "lists": data})
    except Exception as exc:
        log.warning("Could not write checkpoint %s: %s", LISTS_FILE, exc)


def save_state(force=False):
    """Write the dependency queues and progress. Throttled unless force=True."""
    global _last_save
    if not _enabled:
        return
    now = time.monotonic()
    if not force and now - _last_save < MIN_INTERVAL:
        return
    data = {name: _copy(getattr(context, name)) for name in STATE_ATTRS}
    try:
        _atomic_dump(STATE_FILE, {"format": FORMAT, "state": data,
                                  "progress": {k: _copy(v) for k, v in _progress.items()}})
        _last_save = now
    except Exception as exc:
        log.warning("Could not write checkpoint %s: %s", STATE_FILE, exc)


def has_lists():
    return os.path.isfile(LISTS_FILE)


def load():
    """Restore lists, queues and progress into context. Returns (lists_loaded, state_loaded)."""
    global _progress
    lists = _read(LISTS_FILE)
    if lists:
        for name, value in lists["lists"].items():
            if name in LIST_ATTRS:
                setattr(context, name, value)
    state = _read(STATE_FILE)
    if state:
        for name, value in state["state"].items():
            if name in STATE_ATTRS:
                setattr(context, name, value)
        _progress = dict(state.get("progress") or {})
    return bool(lists), bool(state)
