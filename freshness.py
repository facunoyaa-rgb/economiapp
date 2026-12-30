"""¿El último dato de una serie está atrasado respecto de su calendario de publicación?"""
from __future__ import annotations

import pandas as pd

# Meses tolerados entre el inicio del último período publicado y el mes en curso.
MAX_MESES = {"mensual": 4, "trimestral": 9, "semestral": 15}
MAX_DIAS_DIARIA = 14


def is_stale(last: pd.Timestamp | None, frecuencia: str, today: pd.Timestamp) -> bool:
    if last is None or pd.isna(last):
        return True
    if frecuencia == "diaria":
        return (today - last).days > MAX_DIAS_DIARIA
    meses = (today.year - last.year) * 12 + today.month - last.month
    return meses > MAX_MESES.get(frecuencia, MAX_MESES["mensual"])
