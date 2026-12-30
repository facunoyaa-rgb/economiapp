# EconomiApp con los criterios de Carbon Design System

Fecha: 2026-12-29 · Tamaño: cambio chico (diseño corto)

## Intención
Que EconomiApp tenga un aspecto coherente, apoyado en un sistema de diseño reconocido (Carbon, de IBM),
legible para analizar datos y mostrable como parte de un CV.

## Enfoques considerados
| Enfoque | Qué cuesta | Decisión |
|---|---|---|
| Criterios de Carbon como CSS y tokens sobre Dash | Hay que respetar las reglas a mano | **Elegido** |
| `dash-carbon-components` | No oficial, última versión de 2023 | Descartado |
| Web Components o React de Carbon | Paso de compilación o reescritura | Descartado |

## Lo acordado
- Colores de Carbon: tema Gray 100 (oscuro) y tema claro de Carbon.
- IBM Plex Sans, cifras tabulares.
- Espaciado en múltiplos de 8 (con 2, 4 y 12 para lo fino), esquinas rectas.
- Paleta categórica de visualización de datos de Carbon, sin dejar Plotly.
- Sin componentes ni dependencias nuevas.
- La tabla del resumen (rama `tabla-resumen`, otra sesión) se adapta al final, con su commit integrado.

## Decisiones propias (revisables)
- Tema claro: **Gray 10** (fondo #f4f4f4, tarjetas blancas), para conservar la separación en tarjetas.
- Colores como texto: error oscuro #ff8389 (text-error) y éxito claro #198038 (green 60), por contraste.
- Series: las primeras 7 de la paleta de 14 de Carbon, en su orden.
- Líneas de "total" (hoy blancas): color de texto principal.
- Escala tipográfica: 12, 14, 16, 20 y 28 px.
- Sombras solo en globos y menús desplegables.

## Valores (Carbon themes 11.88 / colors 11.64)
| Rol | Oscuro (g100) | Claro (g10) |
|---|---|---|
| fondo | #161616 | #f4f4f4 |
| capa 1 (tarjetas) | #262626 | #ffffff |
| capa 2 | #393939 | #f4f4f4 |
| borde suave | #393939 | #e0e0e0 |
| borde fuerte | #6f6f6f | #8d8d8d |
| texto | #f4f4f4 | #161616 |
| texto secundario | #c6c6c6 | #525252 |
| enlace | #78a9ff | #0f62fe |
| interactivo | #4589ff | #0f62fe |
| foco | #ffffff | #0f62fe |
| error (texto) | #ff8389 | #da1e28 |
| éxito | #42be65 | #198038 |
| aviso (texto) | #f1c21b | #8e6a00 |

Series oscuro: #8a3ffc #33b1ff #007d79 #ff7eb6 #fa4d56 #fff1f1 #6fdc8c
Series claro: #6929c4 #1192e8 #005d5d #9f1853 #fa4d56 #520408 #198038

## Restricciones
- Los colores viven en `assets/style.css`, `ui/theme.py` y `assets/ui.js` (exportación PNG) y deben coincidir;
  una prueba tiene que verificarlo.
- `DARK_TO_LIGHT` se indexa por color oscuro: un mismo valor oscuro no puede necesitar dos claros distintos
  (hoy pasaría con #393939, capa 2 y borde suave).
- Hay colores escritos a mano en `app.py`, `views/explorador.py`, `views/externo.py`, `views/fiscal.py` y
  `views/alta_frecuencia.py` (incluidos `rgba`): pasan a referenciar `ui/theme.py`.

## Fuera de alcance
Menú lateral u otra navegación de la maqueta, cambios de contenido o de datos, despliegue.

## Queda a criterio de quien lo implemente
Nombres de las variables CSS y orden de las tareas.
