# Velocidad de carga inicial — diseño corto

Fecha: 2026-11-30 · Rama: `velocidad-carga` · Tamaño: cambio chico

## Por qué

La app tarda varios segundos en estar usable. Mediciones en producción (2026-11-30):

| Paso | Tiempo |
|---|---|
| Leer caché Parquet en el servidor | 0,3 s |
| Armar la vista Resumen (~80 KB de respuesta) | 0,4 s |
| Descarga completa desde las APIs (caché vencida, >6 h) | 14,5 s en el VPS (23 s en la PC) |
| plotly.min.js que baja el navegador | 1,5 MB comprimido (~4,6 MB para parsear) |

Las dos causas reales son: (1) cuando la caché vence, el primer visitante espera la
descarga completa; (2) el bundle completo de Plotly. La cantidad de series no es el cuello
de botella, así que no se cargan series en etapas.

## Objetivo / no objetivos

- Objetivo: que ninguna visita espere una descarga de APIs si hay caché, y que el primer
  gráfico aparezca antes en visitas nuevas.
- No objetivo: carga escalonada de gráficos o de series (opción B/C descartadas; se mide A primero).
- Anti-objetivo: mostrar datos viejos sin avisar, o que el botón "Actualizar" deje de
  traer datos frescos.

## Enfoques considerados

- **A (elegido)**: actualización en segundo plano + Plotly reducido + arreglo de la serie rota.
- B: A + gráficos escalonados. Más complejidad; se reevalúa después de medir A.
- C: cargar primero algunas series. No ataca ninguna de las dos causas.

## Diseño

1. **Caché "sirve y actualiza" (stale-while-revalidate)** en `pipeline.get_macro_data`:
   - Caché fresca: igual que hoy.
   - Caché vencida: se devuelve al instante y se lanza **un** hilo de descarga en segundo
     plano (single-flight: si ya hay uno corriendo, no se lanza otro). Al terminar, escribe
     la caché y el memo; el próximo render ya muestra los datos nuevos.
   - Sin caché: se descarga en primer plano, como hoy.
   - Botón "Actualizar": sigue siendo bloqueante (el usuario pidió datos frescos), con el
     mismo mínimo de 15 min.
2. **Refresco periódico** (decisión mía): un hilo daemon iniciado con la app revisa cada
   30 min y refresca si la caché pasó `max_age_hours`. Así, después de una noche sin
   visitas, el primero ya encuentra datos frescos. Gunicorn corre con 1 worker, así que hay
   un solo hilo; con `--workers` > 1 seguiría funcionando (cada worker refresca su propia caché
   compartida en disco, protegida por la escritura atómica que ya existe), solo duplica descargas.
3. **Aviso en el panel de estado** (decisión mía): si se están mostrando datos vencidos
   mientras se actualiza, el panel dice "Actualizando en segundo plano…".
4. **Plotly reducido**: servir `plotly.js-basic-dist-min` (scatter, bar, pie) de la misma
   versión de plotly.js que trae el paquete Python, desde `assets/`, y hacer que `dcc.Graph`
   lo use en vez del bundle completo. Se cambia el `<link rel="preload">` en consecuencia.
   Riesgo: hay que verificar que Dash use el bundle propio y no baje igual el completo; si no
   se puede, este punto se descarta y se informa.
5. **Serie rota**: `64.2_POBLACION_NUA_0_0_32_52` devuelve 400 y hace fallar el lote entero
   (que pasa a pedirse serie por serie). Buscar el ID vigente en datos.gob.ar; si no hay, quitarla.

## Verificación

- Tests nuevos: caché vencida → respuesta inmediata + un solo hilo de descarga; sin caché →
  bloqueante; Actualizar → bloqueante.
- Suite existente en verde.
- Medición antes/después en local (Chrome) y en producción: tiempo al primer gráfico y bytes bajados.

## Forma de trabajo

Rama `velocidad-carga`, prueba local (DASH_PORT=8061), OK explícito para fusionar y para
desplegar; backup en /root/backups antes del deploy.

## Resultados (local, 2026-11-30)

- plotly.js: 1,5 MB → 0,33 MB comprimido (brotli); ~4,6 MB → 1,2 MB a parsear. Chrome local: las 9 pestañas
  dibujan con el bundle básico, tema claro y locale es OK, consola sin errores, no se pide el bundle completo.
- Caché vencida: se responde con la caché al instante (antes: 14,5 s en el VPS); la descarga corre en un hilo.
- Serie de pobreza corregida: ya no falla el lote de EPH.
- Pendiente: medir en producción después del deploy.
