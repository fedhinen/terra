"""--terragrunt: lay an imported workspace out as Terragrunt units by service layer.

Runs after a successful import (the flat workspace is validated and its state is
complete). Every aws_<type>__<name>.tf file moves, whole, to the unit of its type
(terra.aws.units). A reference that crosses units becomes a variable fed from a
`dependency` block, and the producer exports it as an output. Terragrunt refuses
dependency cycles, so the unit edges are accepted heaviest first and an edge that
would close a cycle is replaced by the literal value read from the state.

Nothing is applied: each unit carries its import blocks, so the first
`terragrunt run-all apply` imports into that unit's own state. A local check splits
the flat state per unit and runs `terraform plan` on each one, which must report
no changes.
"""
import concurrent.futures
import glob
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from collections import defaultdict

import logging

from terra.aws import units as unitmap
from terra.terraform.import_writer import escape_hcl_string

log = logging.getLogger('terra')

# type.name.attr, optionally data.type.name.attr; not preceded by an identifier or dot
# (so var.x / dependency.x.outputs.y / module paths are left alone).
REF_RE = re.compile(r"(?<![\w.\-])((?:data\.)?aws_[a-z0-9_]+)\.([A-Za-z0-9_\-]+)\.([A-Za-z_][A-Za-z0-9_]*)"
                    r"((?:\.[A-Za-z_][A-Za-z0-9_]*|\[\d+\])*)")   # group 4: trailing path, e.g. [0].id
_PATH_RE = re.compile(r"\.([A-Za-z_][A-Za-z0-9_]*)|\[(\d+)\]")
DEF_RE = re.compile(r'^(resource|data)\s+"([a-z0-9_]+)"\s+"([^"]+)"', re.M)
IMPORT_TO_RE = re.compile(r"^\s*to\s*=\s*((?:data\.)?aws_[a-z0-9_]+\.[A-Za-z0-9_\-]+)\s*$", re.M)

ALL_UNITS_FILE = "data-aws.tf"   # region / caller identity / AZs: every unit gets it
# file("x"), templatefile("x", ...), filebase64("x")...: helper files a unit must carry
FILE_FN_RE = re.compile(r'\b(?:file|filebase64|filebase64sha256|filebase64sha512|filemd5|filesha1|filesha256|filesha512|templatefile)\(\s*"([^"$]+)"')


# -- inventory -----------------------------------------------------------------
class TfFile:
    def __init__(self, path, text, shared=False):
        self.path = path
        self.name = os.path.basename(path)
        self.text = text
        self.shared = shared          # data-*.tf: copied to every unit that uses it
        self.addresses = [
            (f"data.{t}.{n}" if kind == "data" else f"{t}.{n}")
            for kind, t, n in DEF_RE.findall(text)
        ]
        self.tf_type = self._main_type()
        self.unit = None

    def _main_type(self):
        m = re.match(r"^(aws_[a-z0-9_]+?)__", self.name)
        if m:
            return m.group(1)
        first = DEF_RE.search(self.text)
        return first.group(2) if first else None


def scan_workspace(ws):
    """Resource files, shared data files and import blocks of a finished workspace."""
    res_paths = sorted(glob.glob(os.path.join(ws, "aws_*__*.tf")))
    if not res_paths:   # --singlefile parks them in imported/
        res_paths = sorted(glob.glob(os.path.join(ws, "imported", "aws_*__*.tf")))
    files = [TfFile(p, _read(p)) for p in res_paths]
    shared_paths = sorted(set(glob.glob(os.path.join(ws, "data-*.tf")) + glob.glob(os.path.join(ws, "data__*.tf"))))
    shared = [TfFile(p, _read(p), shared=True) for p in shared_paths]

    imports = {}
    seen = set()
    for p in sorted(glob.glob(os.path.join(ws, "import__*.tf")) + glob.glob(os.path.join(ws, "imported", "import__*.tf"))):
        base = os.path.basename(p)
        if base in seen:
            continue
        seen.add(base)
        text = _read(p)
        m = IMPORT_TO_RE.search(text)
        if m:
            imports[m.group(1)] = text.strip() + "\n"
    return files, shared, imports


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def classify(files):
    """Set file.unit; returns {address: unit} and the types that used the fallback."""
    addr_unit, unmapped = {}, set()
    for f in files:
        unit = unitmap.unit_for(f.tf_type) if f.tf_type else None
        if unit is None:
            unmapped.add(f.tf_type or f.name)
            unit = unitmap.FALLBACK_UNIT
        f.unit = unit
        for a in f.addresses:
            addr_unit[a] = unit
    return addr_unit, unmapped


# -- dependency graph ----------------------------------------------------------
def find_refs(text):
    """[(address, attr, match)] for every type.name.attr reference in text."""
    return [(m.group(1) + "." + m.group(2), m.group(3), m) for m in REF_RE.finditer(text)]


def unit_edge_weights(files, addr_unit):
    """{(consumer, producer): number of cross-unit references}."""
    weights = defaultdict(int)
    for f in files:
        for addr, _attr, _m in find_refs(f.text):
            producer = addr_unit.get(addr)
            if producer and producer != f.unit:
                weights[(f.unit, producer)] += 1
    return dict(weights)


def break_cycles(weights):
    """Accept unit edges heaviest first; an edge that would close a cycle is dropped.

    Returns the accepted set of (consumer, producer). Ties go to edges whose producer
    (then consumer) comes first in UNITS, so the result is deterministic.
    """
    order = {u: i for i, u in enumerate(unitmap.UNITS)}
    rank = lambda u: order.get(u, len(order))
    edges = sorted(weights, key=lambda e: (-weights[e], rank(e[1]), rank(e[0])))
    graph = defaultdict(set)
    accepted = set()

    def reaches(src, dst):
        stack, seen = [src], set()
        while stack:
            n = stack.pop()
            if n == dst:
                return True
            if n in seen:
                continue
            seen.add(n)
            stack.extend(graph[n])
        return False

    for consumer, producer in edges:
        if reaches(producer, consumer):
            continue
        graph[consumer].add(producer)
        accepted.add((consumer, producer))
    return accepted


# -- state values --------------------------------------------------------------
def index_show_json(doc):
    """{address: (values, sensitive_values)} from `terraform show -json` output."""
    out = {}
    root = ((doc or {}).get("values") or {}).get("root_module") or {}
    for r in root.get("resources", []):
        out[r["address"]] = (r.get("values") or {}, r.get("sensitive_values") or {})
    return out


def read_state_values(ws):
    proc = subprocess.run(["terraform", "show", "-json"], cwd=ws, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError("terraform show -json failed: " + proc.stderr.decode(errors="replace")[:500])
    return index_show_json(json.loads(proc.stdout.decode() or "{}"))


def hcl_literal(value):
    """A JSON-ish value as an HCL expression."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, str):
        return '"' + escape_hcl_string(value) + '"'
    if isinstance(value, list):
        return "[" + ", ".join(hcl_literal(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{hcl_literal(str(k))} = {hcl_literal(v)}" for k, v in value.items()) + "}"
    return hcl_literal(str(value))


def resolve_path(vals, attr, path):
    """(found, value) of attr followed by a .key / [n] path inside a resource's values."""
    if attr not in vals:
        return False, None
    cur = vals[attr]
    for key, idx in _PATH_RE.findall(path or ""):
        try:
            cur = cur[int(idx)] if idx else cur[key]
        except (KeyError, IndexError, TypeError, ValueError):
            return False, None
    return True, cur


def var_name(addr, attr):
    return re.sub(r"[^A-Za-z0-9_\-]", "_", f"{addr}__{attr}".replace(".", "__"))


# -- rewriting -----------------------------------------------------------------
class UnitPlan:
    """What one unit needs besides its own files."""
    def __init__(self, name):
        self.name = name
        self.files = []
        self.shared = []
        self.helpers = []       # files read with file()/templatefile(), relative to the workspace
        self.inputs = {}        # var -> (producer unit, address, attr)
        self.outputs = {}       # var -> (address, attr)
        self.literals = 0
        self.unresolved = []    # literal needed but no value in state


def rewrite_text(text, unit, addr_unit, accepted, values, plan, producers):
    """Replace cross-unit references in text; records inputs/outputs on the plans."""
    def sub(m):
        addr = m.group(1) + "." + m.group(2)
        attr = m.group(3)
        producer = addr_unit.get(addr)
        if producer is None or producer == unit:
            return m.group(0)
        if (unit, producer) in accepted:
            name = var_name(addr, attr)
            plan.inputs[name] = (producer, addr, attr)
            producers[producer].outputs[name] = (addr, attr)
            return "var." + name + m.group(4)
        found, value = resolve_path(values.get(addr, ({}, {}))[0], attr, m.group(4))
        if not found:
            plan.unresolved.append(f"{addr}.{attr}{m.group(4)}")
            return m.group(0)
        plan.literals += 1
        return hcl_literal(value)
    return REF_RE.sub(sub, text)


def plan_units(files, shared, addr_unit, accepted, values):
    plans = {u: UnitPlan(u) for u in unitmap.UNITS}
    for f in files:
        plans.setdefault(f.unit, UnitPlan(f.unit))
    for f in files:
        plan = plans[f.unit]
        plan.files.append((f, rewrite_text(f.text, f.unit, addr_unit, accepted, values, plan, plans)))
    shared_addrs = {a: s for s in shared for a in s.addresses}
    for plan in plans.values():
        if not plan.files:
            continue
        body = "".join(t for _f, t in plan.files)
        used = {s.name: s for s in shared if s.name == ALL_UNITS_FILE}
        for addr, _attr, _m in find_refs(body):
            s = shared_addrs.get(addr)
            if s is not None:
                used[s.name] = s
        plan.shared = sorted(used.values(), key=lambda s: s.name)
        plan.helpers = sorted(set(FILE_FN_RE.findall(body)))
    return {u: p for u, p in plans.items() if p.files}


# -- rendering -----------------------------------------------------------------
def _sensitive(values, addr, attr):
    return bool(values.get(addr, ({}, {}))[1].get(attr))


def render_root(provider_tf, account, region):
    return f'''# Generated by terra --terragrunt for account {account}, region {region}.
locals {{
  account_id = "{account}"
  region     = "{region}"
}}

generate "provider" {{
  path      = "provider.tf"
  if_exists = "overwrite_terragrunt"
  contents  = <<EOF
{provider_tf.rstrip()}
EOF
}}

# Local state per unit. For a shared backend replace with, e.g.:
# remote_state {{
#   backend = "s3"
#   generate = {{ path = "backend.tf", if_exists = "overwrite_terragrunt" }}
#   config = {{
#     bucket         = "<state-bucket>"
#     key            = "${{path_relative_to_include()}}/terraform.tfstate"
#     region         = "{region}"
#     encrypt        = true
#     use_lockfile   = true
#   }}
# }}
remote_state {{
  backend = "local"
  generate = {{
    path      = "backend.tf"
    if_exists = "overwrite_terragrunt"
  }}
  config = {{
    path = "${{get_parent_terragrunt_dir()}}/.state/${{path_relative_to_include()}}/terraform.tfstate"
  }}
}}
'''


def render_unit_hcl(plan, values):
    lines = ['include "root" {', '  path = find_in_parent_folders("root.hcl")', "}", ""]
    by_producer = defaultdict(dict)
    for name, (producer, addr, attr) in sorted(plan.inputs.items()):
        by_producer[producer][name] = (addr, attr)
    for producer in sorted(by_producer, key=unitmap.UNITS.index):
        lines += [f'dependency "{producer}" {{', f'  config_path = "../{producer}"', "",
                  "  # Real values from the import, so plan works before the producer is applied.",
                  '  mock_outputs_allowed_terraform_commands = ["init", "validate", "plan"]',
                  "  mock_outputs = {"]
        for name, (addr, attr) in sorted(by_producer[producer].items()):
            val = "\"(sensitive)\"" if _sensitive(values, addr, attr) else hcl_literal(values.get(addr, ({}, {}))[0].get(attr))
            lines.append(f"    {name} = {val}")
        lines += ["  }", "}", ""]
    if plan.inputs:
        lines.append("inputs = {")
        for name, (producer, _a, _t) in sorted(plan.inputs.items()):
            lines.append(f"  {name} = dependency.{producer}.outputs.{name}")
        lines.append("}")
    return "\n".join(lines).rstrip() + "\n"


def render_variables(plan):
    return "".join(f'variable "{name}" {{}}\n\n' for name in sorted(plan.inputs)).rstrip() + "\n"


def render_outputs(plan, values):
    out = []
    for name, (addr, attr) in sorted(plan.outputs.items()):
        sens = "\n  sensitive = true" if _sensitive(values, addr, attr) else ""
        out.append(f'output "{name}" {{\n  value = {addr}.{attr}{sens}\n}}\n')
    return "\n".join(out)


def write_layout(tgdir, plans, imports, addr_unit, provider_tf, lock_file, account, region, values, ws=None):
    if os.path.isdir(tgdir):
        shutil.rmtree(tgdir)
    os.makedirs(tgdir)
    _write(os.path.join(tgdir, "root.hcl"), render_root(provider_tf, account, region))
    for unit, plan in plans.items():
        d = os.path.join(tgdir, unit)
        os.makedirs(d)
        by_type = defaultdict(list)
        for f, text in plan.files:
            by_type[f.tf_type or "misc"].append(text.rstrip() + "\n")
        for t, texts in by_type.items():
            _write(os.path.join(d, f"{t}.tf"), "\n".join(texts))
        for s in plan.shared:
            _write(os.path.join(d, s.name), s.text)
        for rel in plan.helpers:
            src = os.path.join(ws, rel) if ws else None
            if src and os.path.isfile(src) and not os.path.isabs(rel) and ".." not in rel.split("/"):
                dst = os.path.join(d, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy(src, dst)
            else:
                log.warning("WARNING: Terragrunt unit %s reads %s, which is not in the workspace", plan.name, rel)
        own = [imports[a] for f, _t in plan.files for a in f.addresses if a in imports]
        if own:
            _write(os.path.join(d, "imports.tf"), "\n".join(own))
        if plan.inputs:
            _write(os.path.join(d, "variables.tf"), render_variables(plan))
        if plan.outputs:
            _write(os.path.join(d, "outputs.tf"), render_outputs(plan, values))
        _write(os.path.join(d, "terragrunt.hcl"), render_unit_hcl(plan, values))
        if lock_file:
            shutil.copy(lock_file, os.path.join(d, ".terraform.lock.hcl"))


def _write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def apply_levels(units, accepted):
    """Units grouped in the order `run --all` applies them: each level only depends on earlier ones."""
    deps = {u: {p for c, p in accepted if c == u and p in units} for u in units}
    order = {u: i for i, u in enumerate(unitmap.UNITS)}
    levels, done = [], set()
    while len(done) < len(units):
        level = sorted((u for u in units if u not in done and deps[u] <= done), key=lambda u: order.get(u, 99))
        if not level:   # cannot happen with break_cycles, but never loop forever
            level = sorted(set(units) - done)
        levels.append(level)
        done.update(level)
    return levels


def render_readme(plans, weights, accepted, unmapped, verify_results):
    units = list(plans)
    total = sum(len(f.addresses) for p in plans.values() for f, _t in p.files)
    literal = sorted((e for e in weights if e not in accepted), key=lambda e: -weights[e])
    lines = [
        "# Layout Terragrunt generado por terra", "",
        f"{total} recursos importados, repartidos en {len(units)} unidades por capa de servicio. "
        "Cada carpeta es un proyecto de Terraform independiente con **su propio state**: "
        "un `plan` en una unidad solo refresca sus recursos.", "",
        "## Cómo funciona", "",
        "- `root.hcl`: provider AWS y backend, comunes a todas las unidades (Terragrunt los genera en cada una).",
        "- `<unidad>/terragrunt.hcl`: incluye `root.hcl` y declara de qué unidades depende (`dependency`) y qué valores recibe (`inputs`).",
        "- `<unidad>/<tipo>.tf`: los recursos, agrupados por tipo.",
        "- `<unidad>/variables.tf` / `outputs.tf`: lo que la unidad recibe de otras y lo que exporta.",
        "- `<unidad>/imports.tf`: bloques `import` para crear el state la primera vez.", "",
        "Cuando una unidad usa un recurso de otra, la referencia viaja así: la unidad productora lo exporta "
        "(`output \"aws_iam_role__X__arn\" { value = aws_iam_role.X.arn }`), la consumidora lo declara "
        "en `dependency` + `inputs` y el recurso usa `var.aws_iam_role__X__arn`. Antes de correr la "
        "consumidora, Terragrunt lee los outputs de la productora; si todavía no tiene state usa "
        "`mock_outputs`, que aquí contienen los valores reales del import, así que `plan` funciona desde el primer día.", "",
        "## Antes del primer apply", "",
        "1. **Elige dónde vive el state.** `root.hcl` usa backend local (`.state/<unidad>/terraform.tfstate`, solo en "
        "esta máquina). Para trabajo en equipo descomenta el bloque `remote_state` de S3 y pon tu bucket "
        "*antes* del primer apply, para no migrar states después.",
        "2. **Permisos.** El apply de importación solo lee AWS y escribe states: un rol de solo lectura alcanza "
        "con backend local; con S3 hace falta escritura en el bucket.",
        "3. **Una sola fuente de verdad.** El workspace plano de terra (`generated/tf-…`) tiene otro state con todo: "
        "al adoptar este layout deja de usarlo, o dos states administrarán los mismos recursos.", "",
        "## Uso", "",
        "```bash",
        "# Primera vez: crea el state de cada unidad importando sus recursos",
        "terragrunt run --all plan     # solo imports, 0 cambios esperados",
        "terragrunt run --all apply    # importa; no modifica nada en AWS",
        "",
        "# Día a día: trabaja en una unidad",
        "cd compute && terragrunt plan && terragrunt apply",
        "",
        "# Ver lo que exporta una unidad",
        "cd security && terragrunt output",
        "```", "",
        "Después del primer apply los `imports.tf` ya no hacen nada y se pueden borrar.", "",
        "Orden en que `run --all` aplica las unidades (las de un mismo paso corren en paralelo):", "",
    ]
    for i, level in enumerate(apply_levels(units, accepted), 1):
        lines.append(f"{i}. " + ", ".join(f"`{u}`" for u in level))
    lines += ["", "## A tener en cuenta", "",
              "- **Si cambias un output** de una unidad productora, aplica también las que dependen de ella "
              "(o `terragrunt run --all apply`).",
              "- **Referencias literales:** las dependencias que habrían formado un ciclo (Terragrunt no los admite) "
              "se escribieron con su valor fijo tomado del state. Si ese recurso cambia (por ejemplo, se recrea), "
              "hay que actualizar el valor a mano."
              + (" Aquí no hubo ninguna." if not literal else " En este layout:")]
    for c, pr in literal:
        lines.append(f"  - `{c}` → `{pr}`: {weights[(c, pr)]} referencias")
    lines += ["", "## Unidades", "",
              "| unidad | recursos | recibe | exporta | literales |", "|---|---|---|---|---|"]
    for u, p in plans.items():
        n = sum(len(f.addresses) for f, _t in p.files)
        lines.append(f"| {u} | {n} | {len(p.inputs)} | {len(p.outputs)} | {p.literals} |")
    lines += ["", "## Dependencias entre unidades", ""]
    for (c, pr), w in sorted(weights.items(), key=lambda kv: -kv[1]):
        how = "dependency" if (c, pr) in accepted else "literal (cerraría un ciclo)"
        lines.append(f"- {c} → {pr}: {w} referencias, {how}")
    if unmapped:
        lines += ["", f"## Tipos sin unidad (colocados en {unitmap.FALLBACK_UNIT})", ""]
        lines += [f"- {t}" for t in sorted(unmapped)]
    if verify_results:
        lines += ["", "## Verificación local (state partido, `terraform plan` por unidad)", ""]
        for u, (ok, secs, msg) in sorted(verify_results.items()):
            lines.append(f"- {u}: {'sin cambios' if ok else msg} ({secs:.0f}s)")
    return "\n".join(lines) + "\n"


# -- local verification --------------------------------------------------------
def split_state(state, addresses):
    """A copy of a v4 state holding only the given resource addresses."""
    keep = []
    for r in state.get("resources", []):
        if r.get("module"):
            continue
        addr = f"{r['type']}.{r['name']}"
        if r.get("mode") == "data":
            addr = "data." + addr
        if addr in addresses:
            keep.append(r)
    out = dict(state)
    out.update(serial=1, lineage=str(uuid.uuid4()), resources=keep, outputs={})
    out.pop("check_results", None)
    return out


def _oneline(text, limit=300):
    return " ".join(text.split())[:limit]


def _has_plugin_cache():
    """True if terraform already has a plugin cache (env var or CLI config file)."""
    if os.environ.get("TF_PLUGIN_CACHE_DIR"):
        return True
    rc = os.environ.get("TF_CLI_CONFIG_FILE") or os.path.expanduser("~/.terraformrc")
    try:
        with open(rc) as f:
            return re.search(r"^\s*plugin_cache_dir\s*=", f.read(), re.M) is not None
    except OSError:
        return False


def _init_unit(vdir, env):
    """terraform init through the normal plugin cache. Run one at a time: parallel
    inits race on a shared cache. No -plugin-dir: combined with a global
    plugin_cache_dir it makes terraform link cache entries into the workspace."""
    p = subprocess.run(["terraform", "init", "-no-color", "-input=false"], cwd=vdir, env=env, capture_output=True)
    return p.returncode == 0, _oneline(p.stderr.decode(errors="replace"))


def resource_changes(plan_json):
    """['update aws_x.y', ...] for resources a plan would change (outputs are ignored:
    a unit's new outputs are not in the split state and are not infrastructure)."""
    out = []
    for rc in (plan_json or {}).get("resource_changes") or []:
        actions = (rc.get("change") or {}).get("actions") or []
        if actions in (["no-op"], ["read"]):
            continue
        out.append(",".join(actions) + " " + rc.get("address", "?"))
    return out


def _plan_unit(vdir, env):
    start = time.time()
    p = subprocess.run(["terraform", "plan", "-no-color", "-input=false", "-lock=false", "-out=tfplan"],
                       cwd=vdir, env=env, capture_output=True)
    if p.returncode != 0:
        lines = (p.stderr or p.stdout).decode(errors="replace").strip().splitlines()
        errors = [l for l in lines if l.startswith("Error")] or lines[-3:]
        return False, time.time() - start, "plan failed: " + _oneline(" ".join(errors))
    show = subprocess.run(["terraform", "show", "-json", "tfplan"], cwd=vdir, env=env, capture_output=True)
    secs = time.time() - start
    try:
        changes = resource_changes(json.loads(show.stdout.decode() or "{}"))
    except ValueError:
        return False, secs, "could not read the plan: " + _oneline(show.stderr.decode(errors="replace"))
    if not changes:
        return True, secs, ""
    more = f" (+{len(changes) - 5} more)" if len(changes) > 5 else ""
    return False, secs, f"{len(changes)} resource change(s): " + "; ".join(changes[:5]) + more


def verify(tgdir, ws, plans, values, workers):
    """Split the flat state per unit and check `terraform plan` reports no changes."""
    state_path = os.path.join(ws, "terraform.tfstate")
    if not os.path.isfile(state_path):
        log.warning("Terragrunt: no terraform.tfstate in the workspace, local check skipped")
        return {}
    with open(state_path) as f:
        state = json.load(f)
    with open(os.path.join(ws, "provider.tf")) as f:
        provider_tf = f.read()
    root = os.path.join(tgdir, ".verify")
    jobs = {}
    for unit, plan in plans.items():
        vdir = os.path.join(root, unit)
        shutil.copytree(os.path.join(tgdir, unit), vdir,
                        ignore=shutil.ignore_patterns("terragrunt.hcl", ".terragrunt-cache"))
        _write(os.path.join(vdir, "provider.tf"), provider_tf)
        addrs = {a for f, _t in plan.files for a in f.addresses} | {a for s in plan.shared for a in s.addresses}
        _write(os.path.join(vdir, "terraform.tfstate"), json.dumps(split_state(state, addrs)))
        tfvars = {name: values.get(addr, ({}, {}))[0].get(attr) for name, (_p, addr, attr) in plan.inputs.items()}
        _write(os.path.join(vdir, "terraform.tfvars.json"), json.dumps(tfvars))
        os.chmod(os.path.join(vdir, "terraform.tfstate"), 0o600)
        os.chmod(os.path.join(vdir, "terraform.tfvars.json"), 0o600)
        jobs[unit] = vdir
    env = dict(os.environ)
    if not _has_plugin_cache():   # download the provider once for all units
        env["TF_PLUGIN_CACHE_DIR"] = os.path.join(root, ".plugin-cache")
        os.makedirs(env["TF_PLUGIN_CACHE_DIR"], exist_ok=True)
    results = {}
    for unit, vdir in list(jobs.items()):
        ok, err = _init_unit(vdir, env)
        if not ok:
            results[unit] = (False, 0.0, "init failed: " + err)
            log.warning("WARNING: Terragrunt unit %s: init failed: %s", unit, err)
            del jobs[unit]
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futures = {ex.submit(_plan_unit, vdir, env): unit for unit, vdir in jobs.items()}
        for fut in concurrent.futures.as_completed(futures):
            unit = futures[fut]
            try:
                results[unit] = fut.result()
            except Exception as e:  # keep the others going
                results[unit] = (False, 0.0, str(e))
            ok, secs, msg = results[unit]
            if ok:
                log.info("PASSED: Terragrunt unit %s, no changes (%.0fs)", unit, secs)
            else:
                log.warning("WARNING: Terragrunt unit %s: %s", unit, msg)
    shutil.rmtree(root, ignore_errors=True)   # holds split state copies
    return results


# -- entry point ---------------------------------------------------------------
def tg_dir_for(workspace):
    ws = os.path.abspath(workspace)
    base = os.path.basename(ws)
    return os.path.join(os.path.dirname(ws), "tg-" + (base[3:] if base.startswith("tf-") else base))


def build_layout(workspace, account, region, workers=4, check=True, values=None):
    """Write generated/tg-<account>-<region> from a finished workspace. Returns a summary dict."""
    ws = os.path.abspath(workspace)
    tgdir = tg_dir_for(ws)
    files, shared, imports = scan_workspace(ws)
    if not files:
        log.warning("Terragrunt: no aws_*__*.tf files in %s, nothing to lay out", ws)
        return {"units": 0}
    addr_unit, unmapped = classify(files)
    if unmapped:
        log.warning("WARNING: Terragrunt: %d type(s) without a unit, placed in %s: %s",
                    len(unmapped), unitmap.FALLBACK_UNIT, ", ".join(sorted(unmapped)))
    weights = unit_edge_weights(files, addr_unit)
    accepted = break_cycles(weights)
    if values is None:
        values = read_state_values(ws)
    plans = plan_units(files, shared, addr_unit, accepted, values)

    with open(os.path.join(ws, "provider.tf")) as f:
        provider_tf = f.read()
    lock = os.path.join(ws, ".terraform.lock.hcl")
    write_layout(tgdir, plans, imports, addr_unit, provider_tf, lock if os.path.isfile(lock) else None,
                 account, region, values, ws=ws)

    literal_edges = sorted(set(weights) - accepted)
    unresolved = [r for p in plans.values() for r in p.unresolved]
    for c, pr in literal_edges:
        log.info("Terragrunt: %s -> %s would close a cycle, %d reference(s) written as literal values",
                 c, pr, weights[(c, pr)])
    if unresolved:
        log.warning("WARNING: Terragrunt: %d reference(s) with no value in state left as-is: %s",
                    len(unresolved), ", ".join(unresolved[:10]))

    results = verify(tgdir, ws, plans, values, workers) if check else {}
    _write(os.path.join(tgdir, "README.md"), render_readme(plans, weights, accepted, unmapped, results))
    summary = {
        "path": tgdir,
        "units": {u: sum(len(f.addresses) for f, _t in p.files) for u, p in plans.items()},
        "dependency_edges": sorted(f"{c}->{p}" for c, p in accepted),
        "literal_edges": [f"{c}->{p}" for c, p in literal_edges],
        "unmapped_types": sorted(unmapped),
        "unresolved_refs": len(unresolved),
        "check": {u: ok for u, (ok, _s, _m) in results.items()},
    }
    return summary
