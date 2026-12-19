# Arquitectura de `terra`

Este documento describe qué hace `terra`, qué soporta, cómo está organizado el código y cuál es su flujo operativo. Para instalación y uso, ver el [README](README.md).

## 1. Qué es

- Es un **fork de [`aws-samples/aws2tf`](https://github.com/aws-samples/aws2tf)**: los commits anteriores a `first commit` vienen de upstream. Está reempaquetado como el paquete Python `terra` v0.1.0 (`pyproject.toml`, build con `uv_build`, entry point `terra = terra.cli:main`).
- Lee infraestructura AWS **ya existente** (boto3, solo lectura), genera **HCL de Terraform y bloques `import {}`**, ejecuta `terraform plan -generate-config-out` y `apply`, y produce un **state local** cuyo plan final debe salir sin cambios (*zero-diff*).
- Además intenta:
  - convertir valores literales en referencias de Terraform (`aws_vpc.x.id`);
  - detectar dependencias e importarlas;
  - reemplazar cuenta y región por `data.aws_caller_identity` / `data.aws_region`.
- Lo que aporta este fork sobre upstream:
  - un **asistente interactivo en español** (`src/terra/cli/`);
  - un **formato de logs** propio (`core/logfmt.py`);
  - el reemplazo de **dependencias que ya no existen en AWS** por su id literal (`core/missing_refs.py`);
  - `--resume` desde el último punto de control, apoyado en un manifiesto (`core/manifest.py`) y en checkpoints del estado del motor (`core/checkpoint.py`);
  - la reorganización del código en paquetes.

## 2. Qué soporta

| Área | Detalle |
|---|---|
| Recursos | ~1.600 tipos `aws_*` mapeados en `patches/aws_dict.py` (cliente boto3, función describe, claves); 107 módulos de consulta `queries/aws_<servicio>.py`; ~200 `patches/fixtf_<servicio>.py` |
| Atajos `-t` | Códigos como `vpc`, `net`, `ec2`, `eks`, `lambda`, `iam`, `s3`… definidos en `aws/resources.py::resource_types()`. `service_catalog()` arma el catálogo del asistente leyendo el código fuente de esa función |
| Entrada | código de servicio, tipo `aws_*` directo, lista separada por comas, `-i <id>` para un solo recurso, `-t stack -i <nombre>` (CloudFormation, con stacks anidados en 2 niveles) o `all` |
| Exclusiones | `-e` tipos, `-sn` texto en el nombre, `-ec2tag clave:valor`; listas fijas en `aws_no_import.py`, `aws_not_implemented.py` y `needid_dict.py` (tipos que exigen un id padre) |
| Data sources | `-dnet` (VPC/subnet), `-dsgs` (security groups), `-dkms` (llaves KMS), `-dkey` (key pairs) |
| Modos | `-m` merge (acumular en el workspace), `-s` un solo `main.tf`, `-f` rápido (multihilo), `-v` solo validar, `-a` aceptar cambios esperados, `--resume` (retoma desde el último punto de control), `--resume-from N` (fuerza la etapa 2–7), `-tv` versión del provider |
| Requisitos | Python ≥3.12, Terraform ≥1.12, AWS CLI v2, jq; trivy opcional (escaneo de seguridad si hay menos de 256 archivos) |
| Límites | una región por ejecución (el asistente las recorre en orden); el state solo se guarda en local, en `generated/tf-<cuenta>-<región>/` |

## 3. Componentes

```
terra (cli/__init__.py)
 ├─ sin args + TTY → cli/wizard.py ──(subproceso por región: python -m terra.main <args>)──┐
 └─ con args       → main.py (motor) ◄─────────────────────────────────────────────────────┘
       ├─ core/      context (estado global mutable), logfmt, manifest (terra.json), checkpoint (*.pkl),
       │             missing_refs, file_ops (permisos), error_handler, timed_interrupt (heartbeat)
       ├─ aws/       build_lists (listas base en paralelo), resources (catálogo y metadatos),
       │             resource_processor (despacho), module_registry, stacks (CloudFormation),
       │             credentials (+ trivy)
       ├─ queries/   aws_<svc>.get_<tipo>() → boto3 → write_import() + add_dependancy()
       ├─ terraform/ cmd_runner (rc() con shell, provider.tf, splitf), import_writer,
       │             terraform_runner (tfplan1/2/3, wrapup), fixtf (posproceso del HCL), dependency
       └─ patches/   aws_dict (metadatos), fixtf_<svc> (manejadores por tipo, con __getattr__ por defecto),
                     base_handler, aws_common, arn_dict
```

| Paquete | Responsabilidad |
|---|---|
| `cli/` | Asistente interactivo: revisa dependencias, valida la sesión AWS, pregunta regiones, servicios y opciones, y lanza el motor |
| `main.py` | Motor: parsea y valida argumentos y orquesta las 10 etapas |
| `core/` | Estado global compartido, logs, manifiesto, referencias a recursos inexistentes, permisos de archivos |
| `aws/` | Listas base, catálogo de tipos, despacho de cada tipo a su consulta, stacks de CloudFormation, credenciales |
| `queries/` | Una función `get_<tipo>` por recurso con lógica propia de consulta |
| `terraform/` | Escritura de `import`, ejecución de `plan`/`apply` y reparación del HCL generado |
| `patches/` | Metadatos de los ~1.600 tipos y manejadores de posproceso por servicio |

### 3.1 Despacho de recursos

`aws/resource_processor.py::call_resource(tipo, id)`:

1. Filtra los tipos excluidos, los que no se pueden importar, los no implementados, los ya procesados (`context.rproc`) y los que exigen un id que no se pasó.
2. `resources.resource_data(tipo, id)` devuelve `(clfn, descfn, topkey, key, filterid)` a partir de `aws_dict`, con reglas especiales según el formato del id (`vpc-`, `arn:aws:iam::`, `subnet-`, `lt-`).
3. Si existe, usa el `get_<tipo>` específico de `AWS_RESOURCE_MODULES[clfn]`; si no, el genérico `getresource()` → `call_boto3()`.
4. Cada recurso encontrado pasa a `import_writer.write_import()`, que escribe `import__<tipo>__<id>.tf`.

### 3.2 Posproceso del HCL

`terraform/fixtf.py::fixtf` recorre línea a línea el `.out` que genera Terraform para cada recurso:

1. `aws_common.aws_common()` aplica las reglas comunes a todos los tipos.
2. `fixtf_<clfn>.<tipo>()` aplica las reglas del tipo y decide si omitir o reescribir la línea. Los tipos sin reglas propias reciben un manejador por defecto vía `__getattr__` del módulo (ver `patches/HANDLER_SYSTEM.md`).
3. Las funciones `deref_*`, `globals_replace` y `rhs_replace` convierten ARNs e ids en referencias de Terraform y registran las dependencias que encuentran.

### 3.3 Colas de dependencias

| Cola | Contenido | Quién la llena |
|---|---|---|
| `context.rdep` | dependencias **conocidas** | los `get_*`, con `add_known_dependancy` |
| `context.rproc` | dependencias **detectadas** al desreferenciar | `fixtf`, con `add_dependancy` |

## 4. Flujo operativo

`main.py::main_new` ejecuta 10 etapas:

1. **Init**: valida los argumentos (con validadores contra inyección), comprueba versiones, sesión AWS y cuenta. Crea `generated/tf-<cuenta>-<región>/{imported,notimported}`, borrándolo antes con `rm -rf` si no es merge. Escribe `provider.tf` y `data-aws.tf` y ejecuta `terraform init`.
2. **Listas base** (`build_lists`): VPCs, subnets, security groups, S3 (verifica el acceso a cada bucket), Lambda, roles, log groups, etc., en paralelo. Sirven para desreferenciar después.
3. **Obtener recursos** del tipo pedido, en secuencia o con un ThreadPool si se usa `-f`. Resultado: `import__*.tf`.
4. **Dependencias conocidas**: hasta 10 pasadas sobre `rdep`. Después:
   - `tfplan1`: `terraform plan -generate-config-out=resources.out`; mueve los recursos no importables a `notimported/`.
   - `tfplan2`: `splitf` parte `resources.out` en un `.out` por recurso → `fixtf` → `aws_*__*.tf`, y `terraform fmt`.
5. y 6. **Dependencias detectadas**: repite importar → plan → reparar mientras `rproc` tenga pendientes, y aplica `missing_refs.unlink_missing`. Si una vuelta no avanza, termina con `exit 011`.
7. **Plan penúltimo** (`tfplan3`):
   - `terraform validate`;
   - compara cuántos `aws_*` hay contra cuántos `import__*`;
   - `terraform plan` → `plan2.json`, con un reintento ante errores de red;
   - aborta si el plan añade o destruye, o si cambia algo fuera de la lista de *drift* permitido (salvo con `-a`).
8. **Validación final** (`wrapup`).
9. **Import** con `terraform apply tfplan`, con barra de progreso.
10. **Comprobación final**:
    - un `terraform plan` que debe salir en 0 cambios (se omite si la etapa 7 salió limpia);
    - mueve los archivos de trabajo a `imported/`;
    - escribe `pyprocessed.txt`, pasa trivy si está instalado, une todo en `main.tf` si se usó `-s`, ajusta permisos de los archivos sensibles y cierra el manifiesto.

Cada salida anticipada imprime un código `exit NNN` que `core/logfmt.py::EXIT_CODES` traduce a una explicación en español.

### 4.1 `--resume` y `--resume-from`

Cada etapa deja un punto de control:

- `terra.json` (`core/manifest.py`): etapa en curso, última completada, **todos** los argumentos (`command.args`), estado (`in_progress`, `failed`, `completed`) y la lista `resumes`.
- `terra-lists.pkl` (`core/checkpoint.py`): las listas de la etapa 2 y las de `build_secondary_lists`; se escriben una vez.
- `terra-state.pkl`: `rproc`, `rdep`, `missing_deps`, `badlist`, cachés y el progreso dentro de la etapa: `stage3_done_types`, `stage4_plan_done`, `loop`/`loop_phase` del bucle 5-6. Se guarda tras cada tipo o dependencia (como mucho cada 30 s) y siempre al cerrar una etapa o fase. Solo guarda el hilo principal; los contenedores se copian antes de serializar porque en `-f` los hilos siguen escribiendo.
- Un `atexit` instalado al crear (o reabrir) el workspace fuerza un último guardado ante cualquier salida (`exit NNN`, Ctrl-C, excepción), marca el manifiesto como `failed` y sugiere `terra --resume -r <región>`.

`main.py::_resume`:

1. Elige el workspace: con `-r`, el de esa región (y de la cuenta actual si hay varios); si no, el `generated/tf-*` más reciente.
2. Exige `terra.json` y `.terraform`; calcula la etapa con `resume_start`: `--resume-from N`, o la siguiente a la última completada, entre 2 y 7 (8–10 vuelven a la 7, porque el `tfplan` de un `apply` fallido ya no sirve).
3. Rehace los argumentos desde `command.args` (los de la línea de comandos ganan) y ejecuta `setup_environment_and_context` sin `setup_workspace` (no hay `rm -rf`). Aborta si la cuenta no es la del workspace.
4. Carga los checkpoints (obligatorios si empieza antes de la 7), y `run_stages(start, ...)` ejecuta de ahí a la 10.

Dentro de cada etapa: la 3 omite los tipos de `stage3_done_types`; la 4 omite `tfplan1` si ya corrió y no hubo dependencias nuevas; el bucle 5-6 termina la vuelta en la que estaba (sin repetir el plan si ya se hizo). `tfplan2` procesa los `aws_*__*.out` que haya aunque ya no exista `resources.out`. En la etapa 7, los recursos que ya están en el state cuentan como importados (apply parcial).

`--resume-from 4` (re-fix) devuelve `imported/aws_*__*.out` al workspace y, como `stage4_plan_done` sigue activo, solo vuelve a pasar fixtf sin consultar AWS ni planear. Si el workspace ya estaba terminado, también devuelve los `import__*.tf` de `imported/` para que cuadren los conteos de la etapa 7.

## 5. Asistente interactivo (`cli/`)

`terra` sin argumentos y en una terminal interactiva abre el asistente:

| Paso | Módulo | Qué hace |
|---|---|---|
| Dependencias | `checks.py` | Versiones de terraform, aws, jq y trivy; carga el catálogo de servicios |
| Sesión | `session.py` | STS `GetCallerIdentity`; permite cambiar a otro perfil de `~/.aws/config` |
| Regiones | `session.py` | Regiones habilitadas (con una lista de respaldo si falla `ec2:DescribeRegions`) |
| Servicios | `services.py` | Por categoría, escribiendo los códigos o todo |
| Opciones | `options.py` | `TOGGLES` y `VALUE_OPTIONS`; `build_args` arma el argv |
| Ejecución | `engine.py` | Lanza `python -m terra.main` por región; la variable `TERRA_ENGINE` lo sustituye en pruebas |

Si una región elegida tiene una ejecución sin terminar (`cli/resume.py::pending_run` lee su `terra.json`), el asistente pregunta si retomarla (`--resume -r <región>`), empezar de nuevo u omitirla; si todas se retoman, no pregunta servicios ni opciones. No admite stacks, `-i` ni `--resume-from`; para eso hay que usar la línea de comandos.

## 6. Archivos del workspace

En `generated/tf-<cuenta>-<región>/`:

| Archivo | Para qué |
|---|---|
| `provider.tf`, `data-aws.tf` | Provider AWS y data sources de cuenta, región y zonas |
| `aws_<tipo>__<id>.tf` | Configuración generada y reparada de cada recurso |
| `import__<tipo>__<id>.tf` | Bloques `import`; al terminar se mueven a `imported/` |
| `imported/`, `notimported/` | Archivos ya procesados y recursos que no se pudieron importar |
| `plan1.json`, `plan2.json`, `final.json` | Salida JSON de cada `terraform plan` |
| `terraform.tfstate` | State local resultante |
| `terra.json` | Manifiesto de etapas y argumentos (lo usa `--resume`) |
| `terra-lists.pkl`, `terra-state.pkl` | Checkpoints del estado del motor (los usa `--resume`) |
| `pyprocessed.txt` | Recursos ya procesados (lo usa `-m`) |
| `missing-deps.txt` | Dependencias que ya no existen en AWS |
| `*.err`, `not-imported.log` | Errores y recursos omitidos |
| `stacks.sh` | Comandos por stack, al importar CloudFormation |

## 7. Cómo añadir un servicio

Hay que tocar varios sitios:

1. `patches/aws_dict.py`: metadatos del tipo (`clfn`, `descfn`, `topkey`, `key`, `filterid`).
2. `queries/aws_<svc>.py` con su `get_<tipo>`, y su registro en `aws/module_registry.py`, si la consulta genérica no basta.
3. `patches/fixtf_<svc>.py` con los manejadores de posproceso, y su import en `terraform/fixtf.py`.
4. `aws/resources.py::resource_types()`, si se quiere un código corto para `-t` (el asistente lo recoge automáticamente).

## 8. Riesgos y deuda técnica conocidos

- **Estado global mutable** (`core/context.py`) compartido entre hilos en modo `-f`: `rproc` y `rdep` se modifican sin locks.
- **Uso intensivo de shell**: `rc()` ejecuta con `shell=True` (`rm -rf`, `cp`, `mv` con globs). Las rutas salen de la cuenta y la región ya validadas, pero es frágil.
- **Sin tests del motor**: `call_resource`, `fixtf` y `tfplan*` no tienen pruebas; `tests/test_cli.py` solo cubre el asistente.
- **Reanudación y stacks**: `-t stack` se repite completo al reanudar la etapa 3 (los `import__*.tf` ya escritos se reaprovechan).
- **README desactualizado**: menciona 267 tests y `requirements-test.txt`, y enlaza a archivos de aws2tf que no existen en este repo (`README-docker.md`, `Stack-Resources.md`).
- **Duplicación**: en `wrapup` el bloque que mueve archivos a `imported/` se repite 4 veces, y la lista de *drift* permitido está duplicada entre `tfplan3` y `wrapup`.
- **Acoplamiento**: añadir un servicio obliga a tocar hasta 4 archivos (sección 7); `aws_dict.py` tiene ~14.000 líneas.

## 9. Cómo verificar

- `uv run pytest`: ejecuta `tests/test_cli.py`.
- `uv run terra -l`: lista los códigos de `-t`.
- En una cuenta de prueba, desde un directorio vacío: `uv run terra -t vpc -r <región>`, y revisar `generated/tf-*/terra.json` y que el plan final dé 0 cambios.
