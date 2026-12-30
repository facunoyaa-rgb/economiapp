"""Tests unitarios para formateo, cálculo de indicadores, Fisher, pipeline multi-fuente y vistas."""
from __future__ import annotations

import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import pipeline
import ui.format
from freshness import is_stale

from indicators import (
    build_actividad_kpis,
    build_dinero_kpis,
    build_externo_kpis,
    build_fiscal_kpis,
    build_high_freq_kpis,
    build_insights,
    build_kpis,
    build_precios_kpis,
    build_summary,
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
    fig.add_scatter(x=[1, 2], y=[1, 2], line=dict(color="#f1c21b"))
    fig.add_scatter(x=[1, 2], y=[3, 4], line=dict(color="#33b1ff"), yaxis="y2")
    fig.update_layout(yaxis2=dict(overlaying="y", side="right"))
    color_dual_axes(fig)
    assert fig.layout.yaxis.tickfont.color == "#f1c21b"
    assert fig.layout.yaxis2.tickfont.color == "#33b1ff"
    assert fig.layout.yaxis2.title.font.color == "#33b1ff"
    assert fig.layout.yaxis2.tickmode == "auto" and fig.layout.yaxis2.showgrid is False


def _rgba(h, a):
    return f"rgba({int(h[1:3], 16)}, {int(h[3:5], 16)}, {int(h[5:7], 16)}, {a})"


def test_light_theme_recolors_figure():
    import plotly.graph_objects as go
    from ui.theme import COLORS, LIGHT_COLORS, SERIES, LIGHT_SERIES, set_theme, themed_figure

    fig = go.Figure()
    fig.add_scatter(x=[1, 2], y=[1, 2], line=dict(color=SERIES[1]), fill="tozeroy",
                    fillcolor=_rgba(COLORS["bad"], 0.08))
    fig.update_layout(yaxis=dict(tickfont=dict(color=COLORS["muted"])))
    set_theme("dark")
    assert themed_figure(fig) is fig
    set_theme("light")
    try:
        d = themed_figure(fig)
        assert d["data"][0]["line"]["color"] == LIGHT_SERIES[1]
        assert d["data"][0]["fillcolor"] == _rgba(LIGHT_COLORS["bad"], 0.08)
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


# --------------------------------------------------------------------------- #
# Regresiones de la evaluación del 2026-12-29: datos mal mostrados
# --------------------------------------------------------------------------- #
def _months(start: str, values: list[float]) -> pd.Series:
    return pd.Series(values, index=pd.date_range(start, periods=len(values), freq="MS", name="Fecha"))


def test_eph_y_pobreza_se_expresan_en_porcentaje():
    raw = pd.DataFrame({"Tasa_Desocupacion": _months("2026-01-01", [0.079]),
                        "Pobreza_Personas": _months("2026-01-01", [0.323])})
    df = derive(raw, [])
    assert df["Tasa_Desocupacion"].iloc[0] == pytest.approx(7.9)
    assert df["Pobreza_Personas"].iloc[0] == pytest.approx(32.3)


def _semestral_fetch(monkeypatch, csv):
    """La API fecha cada semestre un semestre después que el CSV oficial."""
    sid = "pob"
    api = pd.DataFrame({sid: [0.282, 0.323]}, index=pd.to_datetime(["2026-01-01", "2026-07-01"]))
    monkeypatch.setattr(pipeline, "_fetch_api_batch", lambda *a, **k: (api, {}))
    monkeypatch.setattr(pipeline, "_fetch_csv_distribution", csv)
    meta = {"Pobreza_Personas": {"id": sid, "csv_url": "u", "field_title": "f", "frecuencia": "semestral"}}
    return pipeline._fetch_datos_gob_ar(meta, "base", 1, 1)


def test_series_semestrales_usan_las_fechas_del_csv(monkeypatch):
    csv = pd.Series([0.282, 0.323], index=pd.to_datetime(["2025-07-01", "2026-01-01"]))
    series, status = _semestral_fetch(monkeypatch, lambda *a, **k: csv)
    assert list(series["Pobreza_Personas"].index) == list(csv.index)
    assert status["Pobreza_Personas"]["estado"] == "ok"


def test_semestral_sin_csv_no_usa_las_fechas_corridas_de_la_api(monkeypatch):
    def falla(*a, **k):
        raise OSError("sin CSV")

    series, status = _semestral_fetch(monkeypatch, falla)
    assert "Pobreza_Personas" not in series
    assert status["Pobreza_Personas"]["estado"] == "error"


def test_ipim_descarta_el_dato_roto_de_la_fuente():
    config = load_config()
    raw = pd.DataFrame({"IPIM_Nivel_General": _months("2019-08-01", [372.8, 388.3, 4958.05]),
                        "IPC_Nivel_General": _months("2019-08-01", [1.0, 1.0, 1.0])})
    df = pipeline._finalize(raw, config)
    assert df["IPIM_Nivel_General"].max() < 400
    assert df["IPIM_Mensual_Pct"].max() < 10


def test_tarjeta_ipim_no_muestra_un_valor_viejo():
    raw = pd.DataFrame({"IPIM_Nivel_General": _months("2019-08-01", [372.8, 388.3]),
                        "IPC_Nivel_General": _months("2019-08-01", [1.0] * 30)[-1:]})
    raw = raw.combine_first(pd.DataFrame({"IPC_Nivel_General": _months("2019-08-01", [1.0] * 30)}))
    cards = {k.key: k for k in build_precios_kpis(derive(raw, []).reset_index())}
    assert cards["pre-ipim"].value == "Sin datos"


@pytest.mark.parametrize("last,frecuencia,stale", [
    ("2026-10-01", "mensual", False),
    ("2025-02-01", "mensual", True),
    ("2026-07-01", "trimestral", False),
    ("2026-01-01", "trimestral", True),
    ("2026-01-01", "semestral", False),
    ("2025-01-01", "semestral", True),
    ("2026-12-28", "diaria", False),
    ("2026-10-16", "diaria", True),
    ("2027-01-15", "diaria", False),
    (None, "mensual", True),
])
def test_antiguedad_segun_frecuencia(last, frecuencia, stale):
    assert is_stale(last and pd.Timestamp(last), frecuencia, pd.Timestamp("2026-12-29")) is stale


def _data_con_serie_atrasada():
    df = pd.DataFrame({"Fecha": pd.to_datetime(["2025-02-01", "2026-11-01"]),
                       "Canasta_Basica_Total": [1.0, np.nan], "IPC_Nivel_General": [1.0, 2.0]})
    status = {c: {"estado": "ok", "frecuencia": "mensual", "observaciones": 1}
              for c in ("Canasta_Basica_Total", "IPC_Nivel_General")}
    return pipeline.MacroData(df, datetime.now(timezone.utc), "api", status)


def test_cabecera_y_catalogo_avisan_series_atrasadas(monkeypatch):
    import app as web

    monkeypatch.setattr(ui.format, "today", lambda: pd.Timestamp("2026-12-29"))
    data = _data_con_serie_atrasada()
    assert data.stale_series() == ["Canasta_Basica_Total"]
    assert "1/2 series al día" in str(web.status_view(data))
    assert "Atrasada" in str(datos.layout(data))


def test_el_mes_en_curso_se_marca_como_parcial(monkeypatch):
    monkeypatch.setattr(ui.format, "today", lambda: pd.Timestamp("2026-12-29"))
    assert fmt_month(pd.Timestamp("2026-12-01")) == "dic 2026 (parcial)"
    assert fmt_month(pd.Timestamp("2026-11-01")) == "nov 2026"
    assert fmt_month(pd.Timestamp("2027-01-01")) == "ene 2027"


def test_serie_diaria_guardada_solo_por_mes_no_figura_atrasada(monkeypatch):
    monkeypatch.setattr(ui.format, "today", lambda: pd.Timestamp("2026-12-29"))
    df = pd.DataFrame({"Fecha": pd.to_datetime(["2026-12-01"]), "Circulacion_Monetaria": [1.0]})
    status = {"Circulacion_Monetaria": {"estado": "ok", "frecuencia": "diaria", "ultimo_dato": "2026-12"}}
    data = pipeline.MacroData(df, datetime.now(timezone.utc), "api", status)
    assert data.stale_series() == []


def test_css_variables_match_theme():
    from ui.theme import COLORS, LIGHT_COLORS
    css = (Path(__file__).parents[1] / "assets" / "style.css").read_text(encoding="utf-8")
    names = {"bg": "bg", "surface": "surface", "surface_2": "surface-2", "border": "border",
             "border_strong": "border-strong", "text": "text", "muted": "muted", "accent": "accent",
             "link": "link", "good": "good", "bad": "bad", "warn": "warn"}
    for selector, palette in ((":root {", COLORS), (':root[data-theme="light"] {', LIGHT_COLORS)):
        block = css.split(selector, 1)[1].split("\n}", 1)[0]
        for key, var in names.items():
            assert f"--{var}: {palette[key]};" in block, (selector, var)


def test_dark_to_light_has_no_conflicts():
    from ui.theme import COLORS, LIGHT_COLORS, SERIES, LIGHT_SERIES, DARK_TO_LIGHT
    pairs = list(zip(SERIES, LIGHT_SERIES)) + [(COLORS[k], LIGHT_COLORS[k]) for k in COLORS if k != "surface_2"]
    for dark, light in pairs:
        assert DARK_TO_LIGHT[dark] == light, dark


def test_alpha():
    from ui.theme import alpha
    assert alpha("#4589ff", 0.12) == "rgba(69, 137, 255, 0.12)"


def test_no_hardcoded_colors_outside_theme():
    root = Path(__file__).parents[1]
    files = [root / "app.py", *(root / "views").glob("*.py"), *(root / "ui").glob("*.py")]
    pat = re.compile(r"#[0-9a-fA-F]{6}\b|rgba?\(\s*\d")
    bad = [f.name for f in files if f.name != "theme.py" and pat.search(f.read_text(encoding="utf-8"))]
    assert bad == []


def test_png_export_palette_matches_theme():
    from ui.theme import LIGHT_SERIES, DARK_TO_LIGHT
    js = (Path(__file__).parents[1] / "assets" / "ui.js").read_text(encoding="utf-8")
    colorway = js.split("var COLORWAY = [", 1)[1].split("]", 1)[0]
    assert re.findall(r"#[0-9a-f]{6}", colorway) == LIGHT_SERIES
    block = js.split("var DARK_TO_LIGHT = {", 1)[1].split("};", 1)[0]
    assert dict(re.findall(r'"(#[0-9a-f]{6})": "(#[0-9a-f]{6})"', block)) == DARK_TO_LIGHT


@pytest.mark.skipif(shutil.which("node") is None, reason="requiere node")
def test_png_export_keeps_colors_of_a_light_figure():
    # En el tema claro #161616 es texto (línea de total), no el fondo oscuro: no se traduce
    js = (Path(__file__).parents[1] / "assets" / "ui.js").read_text(encoding="utf-8")
    start = js.index("var DARK_TO_LIGHT = {")
    code = js[start:js.index("function slug(", start)]
    script = ("var theme; var document = { documentElement: { getAttribute: function () { return theme; } } };\n"
              + code + 'theme = "light"; var a = lightColor("#161616");\n'
              'theme = null; console.log(a + " " + lightColor("#f4f4f4"));')
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout.strip()
    assert out == "#161616 #161616"


# --------------------------------------------------------------------------- #
# Tabla del Resumen
# --------------------------------------------------------------------------- #
def _summary_df(**cols) -> pd.DataFrame:
    """Panel mensual dic 2023 – nov 2026 (36 meses)."""
    idx = pd.date_range("2023-12-01", "2026-11-01", freq="MS", name="Fecha")
    return pd.DataFrame({c: f(np.arange(len(idx))) for c, f in cols.items()}, index=idx).reset_index()


def _row(df, key, **kwargs):
    kwargs.setdefault("base", pd.Timestamp("2024-12-01"))
    return next(r for _, rows in build_summary(df, **kwargs) for r in rows if r.key == key)


def test_tabla_agrupa_los_indicadores():
    groups = build_summary(_summary_df(), pd.Timestamp("2024-12-01"))
    assert [g for g, _ in groups] == ["Actividad", "Precios y tasas", "Ingresos, crédito y empleo",
                                      "Sector externo y fiscal"]
    assert sum(len(rows) for _, rows in groups) == 21


def test_tabla_indice_varia_en_porcentaje_e_interanual_usa_la_serie_original():
    df = _summary_df(EMAE_Desestacionalizado=lambda i: 100 * 1.01 ** i, EMAE_Original=lambda i: 100 + 0.0 * i)
    r = _row(df, "emae")
    assert (r.value, r.period) == (fmt_num(100 * 1.01 ** 35, 1), "nov 2026")
    assert (r.prev.text, r.prev.sentiment) == ("+1,0%", "good")
    assert (r.yoy.text, r.yoy.sentiment) == ("0,0%", "neutral")
    assert r.base == fmt_num(100 * 1.01 ** 12, 1)
    assert len(r.spark) == 24


def test_tabla_inflacion_muestra_la_interanual_publicada_y_bajar_es_favorable():
    df = _summary_df(Inflacion_Mensual_Pct=lambda i: 5.0 - 0.1 * i, Inflacion_Interanual_Pct=lambda i: 30.0 + 0 * i)
    r = _row(df, "ipc")
    assert (r.value, r.prev.text, r.prev.sentiment) == ("1,50%", f"{MINUS}0,10 pp", "good")
    assert (r.yoy.text, r.yoy.sentiment) == ("30,0%", "neutral")


def test_tabla_serie_trimestral_no_usa_el_relleno_como_periodo():
    # 3T 2026 = 8,3; el panel mensual lo repite en agosto y septiembre
    df = _summary_df(Tasa_Desocupacion=lambda i: np.where(i <= 33, np.where(i >= 31, 8.3, 7.9), np.nan))
    r = _row(df, "desempleo", last_raw={"Tasa_Desocupacion": "2026-07-01"})
    assert (r.value, r.period) == ("8,3%", "3T 26")
    assert (r.prev.text, r.prev.sentiment) == ("+0,4 pp", "bad")


def test_tabla_estado_del_dato_segun_las_series_de_origen():
    df = _summary_df(Saldo_Comercial=lambda i: 100.0 + i)
    assert _row(df, "saldo").status == "Al día"
    assert _row(df, "saldo", stale={"Importaciones_CIF"}).status == "Atrasada"
    vacia = _row(df, "reservas")
    assert (vacia.value, vacia.status, vacia.spark) == (DASH, "Sin datos", [])


def test_resumen_muestra_la_tabla_con_enlaces_al_explorador_y_meses_base(monkeypatch):
    monkeypatch.setattr(ui.format, "today", lambda: pd.Timestamp("2026-12-29"))
    html_ = str(resumen.layout(_data_con_serie_atrasada(), 5))
    assert "?s=EMAE_Desestacionalizado#explorador" in html_
    assert all(m in html_ for m in ("dic 2023", "dic 2024", "dic 2025"))
    assert "kpi-card" not in html_


# --------------------------------------------------------------------------- #
# Legibilidad (revisión final)
# --------------------------------------------------------------------------- #
def _css() -> str:
    return (Path(__file__).parents[1] / "assets" / "style.css").read_text(encoding="utf-8")


def _ratio(a: str, b: str) -> float:
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_selected_controls_are_readable_in_dark():
    from ui.theme import COLORS
    css = _css()
    assert "--Dash-Fill-Interactive-Strong: var(--link);" in css
    checked = css.split('.segmented label:has(input[type="radio"]:checked) {', 1)[1].split("}", 1)[0]
    assert "color: var(--link);" in checked
    assert _ratio(COLORS["link"], COLORS["surface_2"]) >= 4.5


def test_selected_segment_has_a_visible_fill_in_light():
    rule = ':root[data-theme="light"] .segmented label:has(input[type="radio"]:checked) {'
    assert rule in _css()
    body = _css().split(rule, 1)[1].split("}", 1)[0]
    assert "background: var(--surface);" in body and "var(--border-strong)" in body


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_dual_axes_are_tinted_only_with_colors_readable_as_text(theme):
    import plotly.graph_objects as go
    from ui.components import color_dual_axes
    from ui.theme import COLORS, LIGHT_COLORS, SERIES, color, set_theme

    surface = (COLORS if theme == "dark" else LIGHT_COLORS)["surface"]
    set_theme(theme)
    try:
        for c in SERIES:
            fig = go.Figure()
            fig.add_scatter(x=[1], y=[1], line=dict(color=c))
            fig.add_scatter(x=[1], y=[1], line=dict(color=c), yaxis="y2")
            fig.update_layout(yaxis2=dict(overlaying="y", side="right"))
            color_dual_axes(fig)
            expected = c if _ratio(color(c), surface) >= 4.5 else None
            assert fig.layout.yaxis.tickfont.color == expected, c
    finally:
        set_theme("dark")


@pytest.mark.skipif(shutil.which("node") is None, reason="requiere node")
def test_png_export_translates_transparent_fills():
    js = (Path(__file__).parents[1] / "assets" / "ui.js").read_text(encoding="utf-8")
    start = js.index("var DARK_TO_LIGHT = {")
    code = js[start:js.index("function slug(", start)]
    script = ("var document = { documentElement: { getAttribute: function () { return null; } } };\n"
              + code + 'console.log(lightColor("rgba(255, 126, 182, 0.08)"));')
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout.strip()
    assert out == "rgba(159, 24, 83, 0.08)"
    assert "c.fillcolor = lightColor(c.fillcolor)" in js


def test_loading_dots_stay_round():
    assert '[class*="dash-"]:not([class*="dash-dot-spinner"]) {' in _css()
