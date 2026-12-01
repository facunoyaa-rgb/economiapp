"""Tests unitarios para formateo, cálculo de indicadores, Fisher, pipeline multi-fuente y vistas."""
from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from indicators import (
    build_actividad_kpis,
    build_dinero_kpis,
    build_externo_kpis,
    build_fiscal_kpis,
    build_high_freq_kpis,
    build_insights,
    build_kpis,
    build_precios_kpis,
    kpi_inflacion,
    sentiment,
)
from pipeline import derive, derive_daily, get_macro_data, load_config, read_cache, resolve_catalog, write_cache
from ui.format import (
    DASH,
    MINUS,
    fmt_ars,
    fmt_ars_millions,
    fmt_day,
    fmt_month,
    fmt_num,
    fmt_pct,
    fmt_pp,
    fmt_usd_millions,
)
from views import actividad, alta_frecuencia, datos, dinero, explorador, externo, fiscal, precios, resumen


def test_format_es_ar():
    assert fmt_num(1234567.89, 1) == "1.234.567,9"
    assert fmt_num(-12.34, 1) == f"{MINUS}12,3"
    assert fmt_num(None) == DASH
    assert fmt_num(float("nan")) == DASH
    assert fmt_pct(1.66, 2) == "1,66%"
    assert fmt_pp(-0.45, 2) == f"{MINUS}0,45 pp"
    assert fmt_pp(1.15, 2) == "+1,15 pp"
    assert fmt_ars_millions(12_759_078.9, 1) == "$ 12,8 billones"
    assert fmt_ars(1_946_028.12, 2) == "$ 1,95 M"
    assert fmt_usd_millions(8882.58, 0) == "US$ 8.883 M"
    assert fmt_month(pd.Timestamp("2026-08-01")) == "ago 2026"
    assert fmt_day(pd.Timestamp("2026-08-15")) == "15 ago 2026"


def test_semantic_sentiment_directions():
    # Para inflación (direction='down'), una baja es buena y una suba es mala
    assert sentiment(-0.45, "down") == "good"
    assert sentiment(+0.45, "down") == "bad"
    assert sentiment(0.0, "down") == "neutral"

    # Para actividad / salario (direction='up'), una suba es buena
    assert sentiment(+2.1, "up") == "good"
    assert sentiment(-2.1, "up") == "bad"


def test_derive_fisher_and_deflation():
    idx = pd.date_range("2025-01-01", periods=13, freq="MS", name="Fecha")
    raw = pd.DataFrame(
        {
            "IPC_Nivel_General": np.linspace(100.0, 200.0, 13),
            "IPC_Variacion_Mensual": [0.02] * 13,
            "Tasa_Interes_Nominal": [24.0] * 13,  # TNA 24% -> TEM 2%
            "REM_Inflacion_12m": [20.0] * 13,
            "Gasto_Publico_Primario": [1000.0] * 13,
            "Gasto_Publico_Total": [1200.0] * 13,
            "Resultado_Primario_Base_Caja": [100.0] * 13,
            "Exportaciones_FOB": [500.0] * 13,
            "Importaciones_CIF": [400.0] * 13,
            "Expo_Combustibles_Energia": [150.0] * 13,
            "Impo_Combustibles": [50.0] * 13,
            "TC_Mayorista": [1000.0] * 13,
            "Dolar_Blue": [1150.0] * 13,
            "Salarios": [1000.0] * 13,
            "Canasta_Basica_Total": [500.0] * 13,
        },
        index=idx,
    )
    df = derive(raw, ["Gasto_Publico_Primario", "Gasto_Publico_Total", "Resultado_Primario_Base_Caja"])

    # Si TEM == inflación mensual (2%), la tasa real exacta debe ser 0%
    assert pytest.approx(df["Tasa_Interes_Real_Mensual_Exacta"].iloc[-1], abs=1e-9) == 0.0
    assert pytest.approx(df["Tasa_Real_Anualizada_Pct"].iloc[-1], abs=1e-9) == 0.0
    assert df["Tasa_Real_ExAnte_Anual_Pct"].iloc[-1] > 0.0

    # El primer mes (IPC=100) expresado a precios del último mes (IPC=200) se duplica
    assert pytest.approx(df["Gasto_Publico_Primario_Real"].iloc[0]) == 2000.0
    assert pytest.approx(df["Gasto_Publico_Primario_Real"].iloc[-1]) == 1000.0
    assert pytest.approx(df["Intereses_Deuda_Real"].iloc[-1]) == 200.0

    # Inflación interanual entre mes 0 (100) y mes 12 (200) = +100%
    assert pytest.approx(df["Inflacion_Interanual_Pct"].iloc[12]) == 100.0
    assert pytest.approx(df["Saldo_Comercial"].iloc[-1]) == 100.0
    assert pytest.approx(df["Balanza_Energetica"].iloc[-1]) == 100.0
    assert pytest.approx(df["Brecha_Cambiaria_Pct"].iloc[-1]) == 15.0
    assert pytest.approx(df["Ratio_Salario_CBT"].iloc[-1]) == 2.0


def test_derive_daily():
    idx = pd.date_range("2026-01-01", periods=5, freq="D", name="Fecha")
    raw_d = pd.DataFrame(
        {
            "TC_Mayorista": [1000.0, 1000.0, np.nan, 1010.0, 1010.0],
            "Dolar_Blue": [1200.0, 1200.0, 1200.0, 1212.0, 1212.0],
            "Tasa_BADLAR": [30.0] * 5,
            "Tasa_TAMAR": [32.5] * 5,
        },
        index=idx,
    )
    dd = derive_daily(raw_d)
    assert "Brecha_Cambiaria_Pct" in dd.columns
    assert "Spread_TAMAR_BADLAR_pp" in dd.columns
    assert pytest.approx(dd["Brecha_Cambiaria_Pct"].iloc[-1]) == 20.0
    assert pytest.approx(dd["Spread_TAMAR_BADLAR_pp"].iloc[-1]) == 2.5


def test_kpi_inflacion_drop_is_green():
    dates = pd.date_range("2025-07-01", periods=14, freq="MS")
    df = pd.DataFrame(
        {
            "Fecha": dates,
            "Inflacion_Mensual_Pct": [3.0] * 12 + [2.11, 1.66],
            "Inflacion_Interanual_Pct": [40.0] * 14,
        }
    )
    kpi = kpi_inflacion(df)
    assert kpi.available is True
    assert kpi.value == "1,66%"
    assert kpi.deltas[0].sentiment == "good"
    assert f"{MINUS}0,45 pp" in kpi.deltas[0].text


def test_cache_fallback_when_api_offline(tmp_path, monkeypatch):
    cfg = load_config()
    cfg["cache"]["dir"] = str(tmp_path)
    cfg["cache"]["max_age_hours"] = 0  # fuerza a intentar API

    idx = pd.date_range("2026-01-01", periods=3, freq="MS", name="Fecha")
    raw = pd.DataFrame({"EMAE_Desestacionalizado": [140.0, 142.0, 145.0]}, index=idx)
    meta = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "series": {"EMAE_Desestacionalizado": {"estado": "ok", "ultimo_dato": "2026-03", "observaciones": 3}},
    }
    write_cache(cfg, raw, meta)
    assert read_cache(cfg) is not None

    monkeypatch.setattr("pipeline.load_config", lambda _=None: cfg)

    def _boom(_cfg):
        raise ConnectionError("API caída simulada")

    monkeypatch.setattr("pipeline.fetch_all", _boom)

    data = get_macro_data(force=True)
    assert data.source == "cache_desactualizada"
    assert data.error is not None
    assert len(data.df) == 3


def test_catalog_and_all_views_render():
    cfg = load_config()
    cat = resolve_catalog(cfg)
    assert len(cat) >= 75

    data = get_macro_data(force=False)
    assert len(build_kpis(data.df)) == 8
    assert len(build_high_freq_kpis(data.daily_df, data.fx_quotes)) == 8
    assert len(build_actividad_kpis(data.df)) == 8
    assert len(build_precios_kpis(data.df)) == 8
    assert len(build_externo_kpis(data.df)) == 8
    assert len(build_fiscal_kpis(data.df)) == 8
    assert len(build_dinero_kpis(data.df)) == 8
    assert len(build_insights(data.df)) >= 3

    # Verifica que las 8 pestañas rendericen sus componentes Dash sin excepciones
    for mod in [resumen, alta_frecuencia, actividad, precios, externo, fiscal, dinero, datos, explorador]:
        view_div = mod.layout(data, 5)
        assert view_div is not None


# --------------------------------------------------------------------------- #
# Fase 1 de la auditoría UX/UI
# --------------------------------------------------------------------------- #
def _monthly(col: str, values: list[float], start: str = "2024-01-01") -> pd.DataFrame:
    return pd.DataFrame({"Fecha": pd.date_range(start, periods=len(values), freq="MS"), col: values})


def test_arrow_follows_sign_not_sentiment():
    from ui.components import trend_arrow

    assert trend_arrow(-66.0) == "▼"
    assert trend_arrow(12.5) == "▲"
    assert trend_arrow(0.0) == ""
    assert trend_arrow(None) == ""
    assert trend_arrow(float("nan")) == ""


def test_riesgo_pais_drop_is_green_with_down_arrow():
    daily = pd.DataFrame({"Fecha": pd.date_range("2026-10-01", periods=25, freq="B"),
                          "Riesgo_Pais": [900.0] * 24 + [834.0]})
    k = next(k for k in build_high_freq_kpis(daily, []) if k.key == "hf-riesgo")
    d = k.deltas[0]
    assert d.sentiment == "good" and d.trend < 0  # baja = buena, flecha hacia abajo


def test_original_series_do_not_compare_against_previous_month():
    vals = [100 + (i % 12) * 5 for i in range(30)]  # estacionalidad marcada
    df = _monthly("EMAE_Agro", vals)
    k = next(k for k in build_actividad_kpis(df) if k.key == "act-agro")
    first = k.deltas[0]
    assert "mes ant" not in first.text and "i.a." in first.text
    assert first.sentiment == "neutral"


def test_real_values_name_their_base_month():
    from indicators import real_base_month

    df = _monthly("IPC_Nivel_General", [100.0, 102.0, 104.0, np.nan], start="2026-06-01")
    assert real_base_month(df) == "ago 2026"


def test_quote_time_in_argentina():
    from ui.format import fmt_quote_time

    assert fmt_quote_time("2026-11-05T18:55:00.000Z") == "05 nov 15:55"
    assert fmt_quote_time(None) == DASH


# --------------------------------------------------------------------------- #
# Fase 2: navegación, actualización y memoria
# --------------------------------------------------------------------------- #
def test_view_from_hash():
    import app

    assert app.view_from_hash("#fiscal") == "fiscal"
    assert app.view_from_hash("#alta-frecuencia") == "alta_frecuencia"
    assert app.view_from_hash("") == "resumen"
    assert app.view_from_hash(None) == "resumen"
    assert app.view_from_hash("#no-existe") == "resumen"


def _fresh_cache(tmp_path, monkeypatch, minutes_ago: float):
    from datetime import timedelta

    import pipeline

    cfg = load_config()
    cfg["cache"]["dir"] = str(tmp_path)
    cfg["cache"]["max_age_hours"] = 6
    cfg["cache"]["min_refresh_minutes"] = 15
    idx = pd.date_range("2026-01-01", periods=3, freq="MS", name="Fecha")
    catalog = resolve_catalog(cfg)
    raw = pd.DataFrame({c: [1.0, 2.0, 3.0] for c in catalog}, index=idx)
    fetched = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    write_cache(cfg, raw, {"fetched_at": fetched.isoformat(), "series": {}})
    monkeypatch.setattr("pipeline.load_config", lambda _=None: cfg)
    pipeline._MEMO.clear()
    calls = {"n": 0}

    def _fake_fetch(_cfg):
        calls["n"] += 1
        return raw, {}

    monkeypatch.setattr("pipeline.fetch_all", _fake_fetch)
    return calls


def test_refresh_is_ignored_when_cache_is_recent(tmp_path, monkeypatch):
    calls = _fresh_cache(tmp_path, monkeypatch, minutes_ago=4)
    data = get_macro_data(force=True)
    assert calls["n"] == 0
    assert data.refresh_skipped and data.source == "cache"


def test_refresh_downloads_when_cache_is_older_than_min_interval(tmp_path, monkeypatch):
    calls = _fresh_cache(tmp_path, monkeypatch, minutes_ago=30)
    data = get_macro_data(force=True)
    assert calls["n"] == 1
    assert not data.refresh_skipped and data.source == "api"


def test_memo_avoids_rereading_the_cache(tmp_path, monkeypatch):
    import pipeline

    _fresh_cache(tmp_path, monkeypatch, minutes_ago=4)
    first = get_macro_data()
    reads = {"n": 0}
    real_read = pipeline.read_cache

    def _counting_read(cfg):
        reads["n"] += 1
        return real_read(cfg)

    monkeypatch.setattr("pipeline.read_cache", _counting_read)
    second = get_macro_data()
    assert reads["n"] == 0
    assert second.df is first.df


def test_compact_figure_dates_and_long_series():
    import plotly.graph_objects as go

    from ui.components import FLOAT32_MIN_POINTS, compact_figure

    n = FLOAT32_MIN_POINTS + 10
    fechas = pd.date_range("2024-01-01", periods=n, freq="D")
    fig = go.Figure([go.Scatter(x=fechas, y=np.linspace(1000, 1600, n)),
                     go.Scatter(x=fechas[:12], y=np.arange(12, dtype=float))])
    compact_figure(fig)
    assert fig.data[0].x[0] == "2024-01-01"
    assert np.asarray(fig.data[0].y).dtype == np.float32      # serie larga
    assert np.asarray(fig.data[1].y).dtype == np.float64      # serie corta: precisión completa


# --------------------------------------------------------------------------- #
# Fase 3 de la auditoría UX/UI: Explorador, tema claro y doble eje
# --------------------------------------------------------------------------- #
def test_explorer_state_roundtrip_and_validation():
    from views.explorador import DEFAULT_SERIES, parse_state

    valid = {"EMAE_Desestacionalizado", "IPI_Desestacionalizado", "ISAC_Desestacionalizado",
             "IPC_Nivel_General", "d.TC_Mayorista"}
    st = parse_state("?p=10&s=IPC_Nivel_General,d.TC_Mayorista,NoExiste,IPC_Nivel_General"
                     "&t=ia&der=d.TC_Mayorista,EMAE_Desestacionalizado&log=1&base=2020-01-01&desde=nada", valid)
    assert st.series == ["IPC_Nivel_General", "d.TC_Mayorista"]   # sin desconocidas ni duplicadas
    assert st.transform == "ia" and st.log
    assert st.right == ["d.TC_Mayorista"]                          # solo series elegidas
    assert st.base == "2020-01-01" and st.start is None            # fecha inválida descartada
    # sin parámetro s: series por defecto; con s vacío: ninguna
    assert parse_state("?p=5", valid).series == DEFAULT_SERIES
    assert parse_state("?s=", valid).series == []
    assert parse_state("?t=raro", valid).transform == "nivel"


def test_explorer_transforms():
    from views.explorador import transform_series

    idx = pd.date_range("2023-01-01", periods=24, freq="MS")
    level = pd.Series(np.arange(100.0, 124.0), index=idx)
    mm, _ = transform_series(level, "level", "mm", daily=False)
    assert mm.iloc[0] == pytest.approx(1.0)                        # 101/100 - 1
    ia, _ = transform_series(level, "level", "ia", daily=False)
    assert len(ia) == 12 and ia.iloc[0] == pytest.approx(12.0)     # 112/100 - 1
    # una tasa varía en puntos porcentuales, no en %
    rate = pd.Series(np.linspace(10, 33, 24), index=idx)
    pp, _ = transform_series(rate, "rate", "ia", daily=False)
    assert pp.iloc[0] == pytest.approx(rate.iloc[12] - rate.iloc[0])
    # base 100 en la primera fecha disponible desde la base
    b, _ = transform_series(level, "level", "b100", daily=False, base_date=pd.Timestamp("2023-06-15"))
    assert b.loc["2023-07-01"] == pytest.approx(100.0)
    # la suma de 12 meses solo para flujos mensuales
    s12, _ = transform_series(level, "flow", "s12", daily=False)
    assert s12.iloc[0] == pytest.approx(sum(range(100, 112)))
    none, note = transform_series(level, "level", "s12", daily=False)
    assert none is None and "flujos" in note
    none, note = transform_series(rate, "rate", "b100", daily=False)
    assert none is None and note
    # variación % con base negativa: no definida
    neg = pd.Series([-10.0, 5.0], index=idx[:2])
    v, note = transform_series(neg, "flow", "mm", daily=False)
    assert v.empty and note


def test_explorer_daily_lag_tolerates_weekends():
    from views.explorador import transform_series

    days = pd.bdate_range("2024-01-01", "2025-03-31")
    s = pd.Series(np.linspace(800, 1200, len(days)), index=days)
    ia, _ = transform_series(s, "level", "ia", daily=True)
    # 2025-01-06 (lunes) se compara con el último hábil hasta 2024-01-06 (sábado) -> viernes 2024-01-05
    expected = (s.loc["2025-01-06"] / s.loc["2024-01-05"] - 1) * 100
    assert ia.loc["2025-01-06"] == pytest.approx(expected)


def test_explorer_build_with_real_data():
    from views.explorador import ExplorerState, build, series_options

    data = get_macro_data(force=False)
    opts = series_options(data)
    values = {o["value"] for o in opts}
    assert "IPC_Variacion_Mensual" not in values and "d.TC_Mayorista" in values
    st = ExplorerState(series=["Inflacion_Mensual_Pct", "d.TC_Mayorista"], transform="ia",
                       right=["d.TC_Mayorista"])
    res = build(data, st, 5)
    assert res.fig is not None and len(res.fig.data) == 2
    assert res.fig.data[1].yaxis == "y2"
    assert "p.p." in res.fig.layout.yaxis.title.text            # la inflación ya es una tasa
    assert len(res.stats) == 2


def test_dual_axis_takes_series_color():
    import plotly.graph_objects as go
    from ui.components import color_dual_axes

    fig = go.Figure()
    fig.add_scatter(x=[1, 2], y=[1, 2], line=dict(color="#111111"))
    fig.add_scatter(x=[1, 2], y=[3, 4], line=dict(color="#222222"), yaxis="y2")
    fig.update_layout(yaxis2=dict(overlaying="y", side="right"))
    color_dual_axes(fig)
    assert fig.layout.yaxis.tickfont.color == "#111111"
    assert fig.layout.yaxis2.tickfont.color == "#222222"
    assert fig.layout.yaxis2.title.font.color == "#222222"
    assert fig.layout.yaxis2.tickmode == "auto" and fig.layout.yaxis2.showgrid is False


def test_light_theme_recolors_figure():
    import plotly.graph_objects as go
    from ui.theme import COLORS, LIGHT_COLORS, SERIES, LIGHT_SERIES, set_theme, themed_figure

    fig = go.Figure()
    fig.add_scatter(x=[1, 2], y=[1, 2], line=dict(color=SERIES[1]), fill="tozeroy",
                    fillcolor="rgba(255, 123, 114, 0.08)")
    fig.update_layout(yaxis=dict(tickfont=dict(color=COLORS["muted"])))
    set_theme("dark")
    assert themed_figure(fig) is fig
    set_theme("light")
    try:
        d = themed_figure(fig)
        assert d["data"][0]["line"]["color"] == LIGHT_SERIES[1]
        assert d["data"][0]["fillcolor"] == "rgba(209, 69, 59, 0.08)"
        assert d["layout"]["yaxis"]["tickfont"]["color"] == LIGHT_COLORS["muted"]
        assert d["layout"]["template"]["layout"]["font"]["color"] == LIGHT_COLORS["text"]
    finally:
        set_theme("dark")
    assert set_theme("cualquiera") == "dark"


def test_last_date_uses_daily_panel():
    data = get_macro_data(force=False)
    assert data.is_daily("TC_Mayorista") and not data.is_daily("EMAE_Original")
    last = data.last_date("TC_Mayorista")
    assert last == data.daily_df.loc[data.daily_df["TC_Mayorista"].notna(), "Fecha"].max()


# --------------------------------------------------------------------------- #
# Caché "sirve y actualiza"
# --------------------------------------------------------------------------- #
def _blocking_fetch(monkeypatch, tmp_path):
    """Caché vencida (7 h) y un fetch que espera un Event antes de devolver."""
    import threading

    calls = _fresh_cache(tmp_path, monkeypatch, minutes_ago=7 * 60)
    gate = threading.Event()
    import pipeline

    cfg = pipeline.load_config()
    idx = pd.date_range("2026-01-01", periods=4, freq="MS", name="Fecha")
    new_raw = pd.DataFrame({c: [1.0, 2.0, 3.0, 4.0] for c in resolve_catalog(cfg)}, index=idx)

    def _slow_fetch(_cfg):
        calls["n"] += 1
        gate.wait(5)
        return new_raw, {}

    monkeypatch.setattr("pipeline.fetch_all", _slow_fetch)
    monkeypatch.setattr("pipeline.BACKGROUND_SYNC", False)
    return calls, gate


def test_stale_cache_is_served_immediately_and_refreshes_in_background(tmp_path, monkeypatch):
    import pipeline

    calls, gate = _blocking_fetch(monkeypatch, tmp_path)
    data = get_macro_data()
    assert data.source == "cache" and data.refreshing is True
    assert len(data.df) == 3
    gate.set()
    pipeline._BG["thread"].join(5)
    assert calls["n"] == 1
    after = get_macro_data()
    assert after.source == "api" and after.refreshing is False
    assert len(after.df) == 4


def test_only_one_background_refresh_at_a_time(tmp_path, monkeypatch):
    import pipeline

    calls, gate = _blocking_fetch(monkeypatch, tmp_path)
    for _ in range(5):
        assert get_macro_data().refreshing is True
    gate.set()
    pipeline._BG["thread"].join(5)
    assert calls["n"] == 1


def test_background_refresh_failure_keeps_old_cache(tmp_path, monkeypatch):
    calls = _fresh_cache(tmp_path, monkeypatch, minutes_ago=7 * 60)

    def _boom(_cfg):
        calls["n"] += 1
        raise ConnectionError("API caída simulada")

    monkeypatch.setattr("pipeline.fetch_all", _boom)
    data = get_macro_data()
    assert len(data.df) == 3 and data.refreshing is False
    assert data.source == "cache_desactualizada"
    # No se reintenta en cada pedido mientras dura la espera tras un fallo
    get_macro_data()
    assert calls["n"] == 1


def test_no_cache_downloads_in_foreground(tmp_path, monkeypatch):
    import pipeline

    calls = _fresh_cache(tmp_path, monkeypatch, minutes_ago=4)
    for p in tmp_path.iterdir():
        p.unlink()
    pipeline._MEMO.clear()
    data = get_macro_data()
    assert data.source == "api" and calls["n"] == 1


def test_status_shows_background_refresh(tmp_path, monkeypatch):
    from dataclasses import replace

    import app

    _fresh_cache(tmp_path, monkeypatch, minutes_ago=4)
    data = replace(get_macro_data(), refreshing=True)
    assert "Actualizando en segundo plano" in str(app.status_view(data))


def test_index_loads_basic_plotly_bundle():
    import app

    html_ = app.app.server.test_client().get("/").get_data(as_text=True)
    assert "plotly-basic-4.1.1.min.js" in html_
    assert "package_data/plotly.min.js" not in html_


def test_series_without_data_does_not_refresh_on_every_request(tmp_path, monkeypatch):
    """Una serie del catálogo que la fuente nunca devolvió no debe disparar una descarga por pedido."""
    import pipeline

    calls = _fresh_cache(tmp_path, monkeypatch, minutes_ago=4)
    cfg = pipeline.load_config()
    catalog = list(resolve_catalog(cfg))
    idx = pd.date_range("2026-01-01", periods=3, freq="MS", name="Fecha")
    partial = pd.DataFrame({c: [1.0, 2.0, 3.0] for c in catalog[1:]}, index=idx)  # la primera nunca llegó
    write_cache(cfg, partial, {"fetched_at": datetime.now(timezone.utc).isoformat(), "series": {}})
    pipeline._MEMO.clear()

    def _partial_fetch(_cfg):
        calls["n"] += 1
        return partial, {}

    monkeypatch.setattr("pipeline.fetch_all", _partial_fetch)
    for _ in range(5):
        data = get_macro_data()
    assert calls["n"] <= 1
    assert data.refreshing is False
