# Velocidad de carga inicial — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** que ninguna visita espere una descarga de APIs si hay caché, y que el navegador baje un Plotly ~4× más chico.

**Architecture:** `get_macro_data` sirve la caché vencida al instante y lanza una descarga single-flight en un hilo; un hilo daemon refresca cada 30 min. `dcc.Graph` usa `window.Plotly` si ya existe, así que un bundle básico en `assets/` reemplaza al completo.

**Tech Stack:** Python 3.12, Dash 4.5.0, plotly 7.1.0 (plotly.js 4.1.1), pytest.

**Spec:** `docs/superpowers/specs/2026-11-30-velocidad-carga-design.md`

## Global Constraints

- Caché vencida = `cache.max_age_hours` (6). Mínimo entre "Actualizar" = `min_refresh_minutes` (15).
- Botón "Actualizar" (`force=True`) sigue siendo bloqueante.
- Sin caché en disco → descarga bloqueante (como hoy).
- Intervalo del refresco periódico: 30 min.
- Bundle: `plotly.js-basic-dist-min@4.1.1` (misma versión que `plotly/package_data/plotly.min.js`).
- Texto del panel: "Actualizando en segundo plano…".

## Review Focus

1. Descarga en segundo plano que falla → la app sigue sirviendo la caché vieja, no queda marcada "actualizando" para siempre, y reintenta (no en cada request: respeta `MEMO_STALE_RETRY_MINUTES`).
2. Muchos requests simultáneos con caché vencida → un solo hilo de descarga.
3. "Actualizar" mientras corre la descarga en segundo plano → espera el mismo candado, no descarga dos veces.
4. Tests existentes que monkeypatchean `fetch_all` y usan `max_age_hours=0` deben seguir pasando (la descarga en segundo plano no debe filtrarse a otros tests: en tests se ejecuta sincrónica).
5. Gráficos del explorador y del tema claro con el bundle básico: sin errores en consola ni trazas faltantes.

---

### Task 1: Caché "sirve y actualiza" + refresco periódico + aviso

**Files:**
- Modify: `pipeline.py` (`MacroData`, `get_macro_data`, `_load_or_fetch`, nuevos helpers)
- Modify: `app.py` (`status_view`, arranque del refresco periódico)
- Test: `tests/test_dashboard.py`

**Interfaces:**
- `MacroData.refreshing: bool = False` — se están mostrando datos vencidos y hay descarga en curso.
- `pipeline.refresh_in_background(config: dict) -> bool` — lanza el hilo si no hay otro; devuelve si lo lanzó.
- `pipeline.BACKGROUND_SYNC: bool` — si es True (lo ponen los tests), la "descarga en segundo plano" corre en el mismo hilo antes de volver.
- `pipeline.start_periodic_refresh(interval_minutes: int = 30) -> None` — idempotente, hilo daemon.

- [ ] **Step 1: tests que fallan** (usar `_fresh_cache`):
  - `test_stale_cache_is_served_immediately_and_refreshes_in_background`: caché de hace 7 h, `BACKGROUND_SYNC=False` y `fetch_all` que espera un `threading.Event`; `get_macro_data()` vuelve con `source == "cache"` y `refreshing is True` antes de liberar el evento; tras liberar y `join`, `calls["n"] == 1` y el siguiente `get_macro_data()` tiene `source == "api"` y `refreshing is False`.
  - `test_only_one_background_refresh_at_a_time`: caché vencida, fetch bloqueado; 5 llamadas a `get_macro_data()` → `calls["n"] == 1` al final.
  - `test_background_refresh_failure_keeps_old_cache`: fetch que lanza; con `BACKGROUND_SYNC=True`, `get_macro_data()` devuelve los 3 meses de la caché y `refreshing is False`.
  - `test_no_cache_downloads_in_foreground`: dir vacío → `source == "api"`, `calls["n"] == 1`.
  - `test_status_shows_background_refresh`: `app.status_view(replace(data, refreshing=True))` contiene "Actualizando en segundo plano".
- [ ] **Step 2:** `pytest -q` → los 5 nuevos fallan.
- [ ] **Step 3:** implementar. `_load_or_fetch(config, force, allow_stale: bool)`: con caché vencida y `allow_stale`, devolver la caché (`source="cache"`) y que `get_macro_data` llame a `refresh_in_background`. El hilo toma `_FETCH_LOCK`, llama `_load_or_fetch(config, force=True, allow_stale=False)` y hace `_memo_put`. Memo de caché vencida: no relanzar antes de `MEMO_STALE_RETRY_MINUTES` tras un fallo. `start_periodic_refresh` se llama en `app.py` salvo si `ECONOMIAPP_NO_BG_REFRESH=1`.
- [ ] **Step 4:** `pytest -q` → todo en verde.
- [ ] **Step 5:** commit.

### Task 2: Plotly básico

**Files:**
- Create: `assets/plotly-basic-4.1.1.min.js` (de npm, verificar integridad sha512 del tarball)
- Modify: `app.py` (`_plotly_bundle_url` / preload apuntando al asset; locale `es` debe cargar después del bundle)
- Test: `tests/test_dashboard.py`

- [ ] **Step 1: test que falla** `test_index_preloads_basic_plotly`: `app.app.index()` contiene `plotly-basic-4.1.1.min.js` y no `package_data/plotly.min.js`.
- [ ] **Step 2:** falla.
- [ ] **Step 3:** bajar el tarball, verificar sha512 `1oNF8PeQx2hv/y7tqEVWKD3JGwn/MGEMQ8mL9HUwsaqG9FGy/OU5FHUHvzqbqxN4mnwZGI9abTiE775C4kkjMQ==`, copiar el .js. Asegurar que el locale es se registre (el script externo debe ejecutarse con `window.Plotly` definido; si no, registrar el locale desde `assets/`).
- [ ] **Step 4:** test en verde + Chrome local (DASH_PORT=8061): todas las pestañas, explorador, tema claro, sin errores de consola, en la pestaña Red no se pide `plotly.min.js`.
- [ ] **Step 5:** commit.

### Task 3: Serie de pobreza

**Files:** Modify: `config.json` (`pobreza_personas.id` → `64.2_POBLACION_NUA_0_0_34_74`)

- [ ] **Step 1:** `fetch_all_bundle` sin el mensaje "Falló lote datos.gob.ar" y `pobreza_personas` con estado ok.
- [ ] **Step 2:** commit.

### Task 4: Medición

- [ ] Medir en local antes/después (primer gráfico visible, bytes JS) y anotar en el spec.
