# terra — guía de uso del logo

## Idea

**Brote en estratos.** Un brote que nace de capas de suelo. La infraestructura AWS que ya existe es la tierra, el
código Terraform es lo que crece. Las capas remiten a la organización por servicio de Terragrunt.

## Versiones

| Archivo (`svg/`) | Uso |
|---|---|
| `terra-horizontal.svg` | Versión principal: README, docs, cabeceras |
| `terra-stacked.svg` | Espacios cuadrados: portadas, slides |
| `terra-symbol.svg` | Avatar, icono, cuando el nombre ya aparece cerca |
| `terra-symbol-small.svg` | Dibujo simplificado para ≤ 32 px (favicon, iconos) |
| `terra-wordmark.svg` | Solo el nombre, cuando el símbolo ya está presente |
| `*-dark.svg` | Sobre fondos oscuros (colores aclarados) |
| `*-black.svg` / `*-white.svg` | Un solo color: impresión, grabado, fondos fotográficos |
| `*-mono-2e7d4f.svg` | Un solo color, en el verde de marca |

Iconos web en `web/` (favicon.ico, PNG, apple-touch, manifest y `head-snippet.html`).

## Color

| Nombre | HEX | RGB | Uso |
|---|---|---|---|
| Hoja | `#2E7D4F` | 46 125 79 | Hojas y tallo; color principal de marca |
| Tierra | `#8A5A3B` | 138 90 59 | Estratos |
| Tinta | `#1F2A22` | 31 42 34 | Wordmark sobre fondos claros |
| Hoja (oscuro) | `#6FCF8E` | 111 207 142 | Hojas sobre fondos oscuros |
| Tierra (oscuro) | `#C98E62` | 201 142 98 | Estratos sobre fondos oscuros |
| Papel | `#F2EFE6` | 242 239 230 | Wordmark sobre oscuro; fondo del app icon |

Sobre blanco, Hoja y Tinta superan el contraste AA para elementos gráficos.

## Espacio libre y tamaño mínimo

- **Espacio libre:** deja alrededor del logo, como mínimo, la altura del estrato superior × 2. Ningún otro elemento
  debe entrar en esa zona.
- **Tamaño mínimo:** horizontal a 96 px de ancho (24 mm en impresión); símbolo a 16 px usando
  `terra-symbol-small.svg`.

## Tipografía

El wordmark "terra" está dibujado a mano con trazos de 26 unidades, terminaciones redondas y arcos de un solo radio.
Es un dibujo vectorial, no una fuente: no lo vuelvas a escribir con otra tipografía.

## No hacer

- No cambiar los colores ni invertir hoja y tierra.
- No estirar, rotar ni inclinar el logo.
- No añadir sombras, degradados ni contornos.
- No quitar el estrato inferior ni añadir más capas.
- No poner el logo a color sobre fondos con poco contraste: usa la versión `-dark` o la de un solo color.
- No cambiar la escala ni la posición del wordmark respecto al símbolo en los lockups.
