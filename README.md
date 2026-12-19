<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/brand/svg/terra-horizontal-dark.svg">
  <img src="assets/brand/svg/terra-horizontal.svg" width="320" alt="terra">
</picture>

`terra` lleva a Terraform la infraestructura AWS que ya existe. Lee la cuenta con boto3 (solo lectura), genera el
HCL y los bloques `import {}`, importa todo a un state local y comprueba que el `terraform plan` final sale sin
cambios.

Además:

- convierte valores literales en referencias de Terraform (`aws_vpc.main.id` en vez de `vpc-0abc…`);
- encuentra las dependencias de cada recurso y también las importa;
- sustituye la cuenta y la región por `data.aws_caller_identity` / `data.aws_region`;
- si una dependencia ya no existe en AWS, deja su id literal en vez de fallar;
- puede repartir el resultado en unidades de Terragrunt por capa de servicio;
- si una ejecución se interrumpe, la retoma desde su último punto de control.

Es un fork de [aws-samples/aws2tf](https://github.com/aws-samples/aws2tf). Cómo está organizado el código y cómo
fluye una ejecución: [ARCHITECTURE.md](ARCHITECTURE.md).

## Requisitos

| Herramienta | Mínimo | Recomendado | Para qué |
|---|---|---|---|
| [uv](https://docs.astral.sh/uv/) | — | — | Instala terra y su Python (≥ 3.12) |
| [Terraform](https://developer.hashicorp.com/terraform/install) | 1.8.0 | 1.12.0 | Plan, import y validación |
| [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) | 2.0.0 | 2.31.4 | Credenciales y perfiles |
| jq | 1.6 | 1.6 | Opcional: reporte de seguridad |
| [trivy](https://trivy.dev) | 0.48.0 | 0.67.0 | Opcional: escaneo de seguridad del código generado |
| [Terragrunt](https://terragrunt.gruntwork.io) | — | — | Solo para usar la salida de `--terragrunt` |

Las credenciales de AWS necesitan al menos permisos de lectura. Funciona en macOS y Linux.

## Instalación

```bash
uv tool install git+ssh://git@github.com/fedhinen/terra.git
terra -h
```

Para actualizar: `uv tool install --force git+ssh://git@github.com/fedhinen/terra.git` (añade `@<tag>` al final
para fijar una versión).

Ejecútalo desde un directorio de trabajo vacío: todo se escribe en `generated/`.

## Uso

### Asistente interactivo

Ejecutar `terra` sin argumentos en una terminal abre un flujo guiado:

1. Comprueba que estén instaladas las herramientas de la tabla de requisitos.
2. Valida la sesión con STS (`AWS_PROFILE`, `AWS_ACCESS_KEY_ID`…). Si falla, deja elegir otro perfil de
   `~/.aws/config`.
3. Pregunta las regiones. Cada región es una ejecución aparte, una tras otra.
4. Pregunta los servicios: por categoría, escribiendo los códigos (`vpc`, `ec2`, `s3`…) o todos.
5. Opcionalmente, pregunta las opciones avanzadas. Muestra los comandos equivalentes y los ejecuta.

Si una región tiene una ejecución sin terminar, el asistente muestra en qué etapa se quedó y pregunta si
retomarla, empezar de cero u omitir la región.

### Línea de comandos

Con cualquier argumento, o fuera de una terminal interactiva, `terra` va directo al importador. Los stacks
(`-t stack`), los recursos sueltos (`-i`) y `--resume-from` solo están disponibles así.

```bash
terra -t vpc -r eu-west-1                  # todas las VPC de la región
terra -t aws_vpc -i vpc-0abc123            # una VPC concreta
terra -t vpc,efs,aws_sagemaker_domain      # varios tipos: códigos de servicio o tipos aws_*
terra -t ecs -m                            # añadir recursos a lo ya importado (merge)
terra -t aws_s3_bucket -i mi-bucket -m     # añadir un bucket concreto
terra -t stack -i mi-stack                 # todo lo que despliega un stack de CloudFormation
terra -r eu-west-1                         # toda la región (lento; prueba -f)
```

`terra -l` lista todos los códigos de servicio que acepta `-t`. Los tipos `aws_*` soportados están en
[Terraform-Resources.md](Terraform-Resources.md).

### Opciones

| Opción | Efecto |
|---|---|
| `-t`, `--type` | Qué importar: código de servicio, tipo `aws_*`, lista separada por comas o `stack` |
| `-i`, `--id` | Id de un recurso concreto (o nombre del stack con `-t stack`) |
| `-r`, `--region` / `-p`, `--profile` | Región y perfil de AWS |
| `-m`, `--merge` | Añade al workspace existente en vez de empezar de cero |
| `-s`, `--singlefile` | Un solo `main.tf` en vez de un archivo por recurso |
| `-f`, `--fast` | Modo multihilo |
| `-e`, `--exclude` | Tipos a excluir, separados por comas |
| `-sn`, `--skipname` | Omite los recursos cuyo nombre contenga este texto |
| `-ec2tag` | Solo instancias EC2 con esta etiqueta, p. ej. `"project:mi valor"` |
| `-dnet` / `-dsgs` / `-dkms` / `-dkey` | Usa data sources en vez de recursos para VPC y subnets / security groups / llaves KMS / key pairs (útil si otro equipo gestiona esos recursos) |
| `-tv`, `--tv` | Versión del provider AWS (por defecto 6.53.0; no se valida) |
| `-a`, `--accept` | Acepta los cambios esperados en el plan |
| `-v`, `--validate` | Valida y termina |
| `--log-streams` | También importa los log streams de CloudWatch (se omiten por defecto) |
| `--terragrunt` | También escribe el resultado como unidades de Terragrunt |
| `--resume` / `--resume-from N` | Retoma una ejecución interrumpida (ver abajo) |
| `-w`, `--warn` / `--status` / `-d`, `--debug` | Más salida: avisos, estado cada 20 s, depuración |

## Qué genera

Cada ejecución trabaja en `generated/tf-<cuenta>-<región>/`:

- los `.tf` generados y el state local (`terraform.tfstate`);
- `terra.json`: el manifiesto de la ejecución (argumentos, etapa alcanzada, recuentos, errores);
- `terra-lists.pkl` / `terra-state.pkl`: los puntos de control que usa `--resume`;
- `stack-unprocessed.err` / `stack-null.err` con `-t stack`: los recursos del stack que no se pudieron procesar.

La salida por consola y `terra.log` comparten formato: cada etapa como `▶ [n/10]`, iconos ✔ / ▲ / ✖ por nivel, y
cada código `exit NNN` explicado en una frase (qué pasó y qué hacer). Los mensajes conocidos se muestran en español
(tablas `RULES` y `EXIT_CODES` de `src/terra/core/logfmt.py`).

El state solo se guarda en local. Para un backend compartido, usa `--terragrunt` y configura S3 en su `root.hcl`.

## Retomar una ejecución interrumpida

En cuentas grandes una ejecución puede durar horas. Si se corta (red, credenciales caducadas, Ctrl-C, un
`exit NNN`), corrige la causa y ejecuta:

```bash
terra --resume -r eu-west-1
```

Reutiliza el workspace de la región y los argumentos originales guardados en `terra.json` (los que pases ahora
tienen prioridad), y continúa donde se quedó:

| Se cortó en | Retoma |
|---|---|
| Etapa 2 | La etapa 2 de nuevo |
| Etapa 3 | Solo los tipos que faltaban por consultar |
| Etapa 4 | Las dependencias pendientes; no repite `terraform plan` si ya se ejecutó |
| Etapas 5–6 | El ciclo de dependencias en el que estaba |
| Etapas 7–10 | La etapa 7 (el plan de un apply fallido ya no sirve); lo que ya está en el state cuenta como importado |

`--resume-from N` fuerza la etapa N (2–7):

- `4` vuelve a aplicar los arreglos de `fixtf_*.py` sobre la config guardada en `imported/*.out`, sin consultar
  AWS ni volver a planificar. Úsalo después de corregir un handler.
- `3` vuelve a consultar todos los tipos.
- `7` solo reintenta el plan y el import.

Sin `-r`, se retoma el `generated/tf-*` más reciente. La cuenta de AWS tiene que ser la del workspace.

## Terragrunt por capa de servicio

En cuentas grandes, un único state hace que cada `terraform plan` refresque todo. Con `--terragrunt`, al terminar
el import terra escribe también `generated/tg-<cuenta>-<región>/` con una unidad por capa: `networking`,
`security`, `storage`, `data`, `containers`, `compute`, `analytics`, `machinelearning`, `integrations` y
`development`. Las capas vacías se omiten. Cada tipo va a la unidad de su servicio (`src/terra/aws/units.py`).

- Una referencia a un recurso de otra unidad se convierte en una variable alimentada por un bloque `dependency`.
  Los mock outputs llevan los valores reales, así que `plan` funciona antes de aplicar la unidad productora.
- Terragrunt no admite ciclos: si una referencia cerraría uno, se escribe como valor literal. El `README.md` del
  layout las lista.
- Antes de terminar, terra parte el state por unidad y ejecuta `terraform plan` en cada una, en paralelo. Todas
  tienen que salir sin cambios.

Para una ejecución ya completada, `terra --resume --terragrunt -r <región>` escribe solo el layout, sin repetir el
import.

```bash
cd generated/tg-<cuenta>-<región>
terragrunt run --all plan      # la primera vez: solo bloques import, sin cambios
terragrunt run --all apply     # importa cada unidad a su propio state; no cambia nada en AWS
cd compute && terragrunt plan  # en el día a día: solo se refresca esa unidad
```

Antes del primer apply:

1. **Elige el backend.** `root.hcl` usa un backend local. Para trabajar en equipo, descomenta el bloque S3 antes,
   así nunca hay que migrar states.
2. **Permisos.** El apply del import solo lee AWS y escribe state: con backend local basta un rol de solo lectura.
3. **Una sola fuente de verdad.** Deja de usar el workspace plano (`generated/tf-…`) cuando adoptes el layout.

Después, los `imports.tf` no hacen nada y se pueden borrar. Si cambian los outputs de una unidad, aplica también
las que dependen de ella. Las referencias escritas como literales no siguen los cambios de su recurso: actualízalas
a mano si ese recurso se reemplaza.

## Log streams de CloudWatch

No se importan salvo con `--log-streams` o `-t aws_cloudwatch_log_stream`. Son efímeros (Lambda y ECS crean uno
por contenedor), puede haber miles por log group y casi nunca pertenecen a la IaC. Si algo referencia el ARN de un
stream (p. ej. una política IAM), queda como ARN literal; su log group sí se importa.

## Desarrollo

```bash
git clone git@github.com:fedhinen/terra.git
cd terra
uv sync
uv run terra -h
uv run pytest
```

```
src/terra/
  cli/        asistente interactivo y punto de entrada (`terra`)
  main.py     motor de import (las 10 etapas)
  core/       estado compartido, logs, manifiesto, checkpoints
  aws/        credenciales, listas de recursos, stacks, unidades de Terragrunt
  terraform/  ejecución de terraform, dependencias, fixtf, layout de Terragrunt
  queries/    consultas boto3 por servicio (aws_*.py)
  patches/    post-proceso de Terraform por servicio (fixtf_*.py)
```

- [ARCHITECTURE.md](ARCHITECTURE.md): componentes, flujo de una ejecución y qué aporta este fork.
- [src/terra/patches/README.md](src/terra/patches/README.md): cómo funcionan los handlers `fixtf_*`.
- [assets/brand/GUIDELINES.md](assets/brand/GUIDELINES.md): uso del logo.

## Reportar errores

Es imposible probar todas las combinaciones de recursos de AWS. Si algo falla, abre un issue en
[fedhinen/terra](https://github.com/fedhinen/terra/issues) con:

- el comando que ejecutaste;
- el error y las líneas de `terra.log` que lo rodean;
- con `-t stack`, el contenido de `stack-unprocessed.err` y `stack-null.err`.

## Licencia

MIT-0, heredada de aws2tf. Ver [LICENSE](LICENSE).
