"""Arreglo 220: la caída máxima del informe de validar-futuros cuenta lo abierto a precio de marca (SOLO EL INFORME).

Antes `simular_cartera` medía la caída solo con el capital después de cada cierre: un largo 2x que se iba −4 % mientras
estaba abierto y luego cerraba en tablas daba 0 %. Ahora la curva lleva además un punto al cierre de cada vela de 4 h con
algo abierto, valorado a precio de marca (el último precio donde falta la marca, como el 202), igual que Spot valora a
mercado en backtest.curva_diaria. La caída de solo lo cerrado queda en `caida_max_cerrado_pct`.
No cambia: C.aplicar_frenos, el freno de −15 % (futuros/config.py), las detenciones, el Monte Carlo ni las compuertas.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from sobreviviente import reglamento as RGL
from sobreviviente.futuros import config
from sobreviviente.futuros import validar as VF

T0 = pd.Timestamp("2024-03-01 00:00", tz="UTC")
H4 = pd.Timedelta(hours=4)


@pytest.fixture
def reg(tmp_path):
    return RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos")})


def _mercado(reg, cierres_marca, cierres_velas=None, con_marca=True) -> VF.MercadoF1:
    """SOLUSDT con velas de 4 h desde T0; `cierres_*`: el cierre de cada vela."""
    cfg = config.leer(reg)
    idx = pd.date_range(T0, periods=len(cierres_marca), freq="4h")
    cv = np.asarray(cierres_velas if cierres_velas is not None else [100.0] * len(idx), dtype=float)
    v = pd.DataFrame({"open": cv, "high": cv * 1.001, "low": cv * 0.999, "close": cv, "volume": 1e6,
                      "quote_volume": 5e7}, index=idx)
    cm = np.asarray(cierres_marca, dtype=float)
    mk = pd.DataFrame({"open": cm, "high": cm, "low": cm, "close": cm}, index=idx)
    return VF.MercadoF1(reg, cfg, {"SOLUSDT": v}, {}, {"SOLUSDT": mk} if con_marca else {}, {}, pd.DataFrame(), {},
                        dict(VF.FILTROS_2026_11_16), {"SOLUSDT": 1.25})


def _fila(lado="LARGO", entrada=100.0, stop=95.0, velas_abierta=6, pnl_unidad=0.0):
    return {"simbolo": "SOLUSDT", "lado": lado, "t_senal": T0 - H4, "t_decision": T0, "precio_plan": entrada,
            "stop": stop, "fuerza": 1.0, "entrada": entrada, "t_salida": T0 + velas_abierta * H4,
            "pnl_unidad": pnl_unidad, "liquidada": False, "comision_pct": 0.05, "apalancamiento": 2.0,
            "funding_8h_pct": 0.0}


def test_largo_2x_con_perdida_abierta_y_sin_cierres_en_contra_muestra_caida(reg):
    m = _mercado(reg, [100, 98, 96, 97, 99, 100, 100, 100])       # la marca baja a 96 mientras está abierto
    r = VF.simular_cartera(pd.DataFrame([_fila()]), m)
    assert r["operaciones"] == 1 and r["capital_final"] == pytest.approx(r["capital_inicial"])   # cerró en tablas
    op = r["_ops"].iloc[0]
    assert op["apalancamiento_real"] <= 2.0 and op["cantidad"] > 0
    assert r["caida_max_cerrado_pct"] == 0.0                       # lo de antes: solo cierres
    esperada = op["cantidad"] * ((100 - 96) + 100 * 0.05 / 100) / r["capital_inicial"] * 100
    assert r["caida_max_pct"] > 0 and r["caida_max_pct"] == pytest.approx(esperada)


def test_sin_vela_de_marca_usa_el_ultimo_precio(reg):
    m = _mercado(reg, [100] * 8, cierres_velas=[100, 98, 96, 97, 99, 100, 100, 100], con_marca=False)
    r = VF.simular_cartera(pd.DataFrame([_fila()]), m)
    op = r["_ops"].iloc[0]
    assert r["caida_max_pct"] == pytest.approx(op["cantidad"] * 4.05 / r["capital_inicial"] * 100)
    m = _mercado(reg, [100, np.nan, np.nan, 97, 99, 100, 100, 100], cierres_velas=[100, 98, 96, 97, 99, 100, 100, 100])
    r2 = VF.simular_cartera(pd.DataFrame([_fila()]), m)              # marca con huecos: el último precio los tapa
    assert r2["caida_max_pct"] == pytest.approx(r["caida_max_pct"])


def test_la_marca_manda_sobre_el_ultimo_precio(reg):
    m = _mercado(reg, [100, 98, 96, 97, 99, 100, 100, 100], cierres_velas=[100] * 8)
    r = VF.simular_cartera(pd.DataFrame([_fila()]), m)
    assert r["caida_max_pct"] > 0.5


def test_corto_con_ganancia_abierta_que_crece_casi_no_da_caida(reg):
    m = _mercado(reg, [100, 99, 98, 97, 96, 95, 95, 95])
    r = VF.simular_cartera(pd.DataFrame([_fila("CORTO", stop=105.0, pnl_unidad=5.0)]), m)
    assert r["caida_max_pct"] < 0.05                               # solo la comisión de entrada


def test_ganancia_abierta_que_se_devuelve_si_es_caida(reg):
    m = _mercado(reg, [100, 98, 96, 97, 99, 100, 100, 100])       # el corto llega a ganar 4 y lo devuelve
    r = VF.simular_cartera(pd.DataFrame([_fila("CORTO", stop=105.0)]), m)
    assert r["caida_max_cerrado_pct"] == 0.0 and r["caida_max_pct"] > 0.5


def test_nunca_sale_menor_que_la_de_solo_cierres(reg):
    m = _mercado(reg, [100, 101, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111])
    filas = [_fila(velas_abierta=2, pnl_unidad=-4.0),
             {**_fila(velas_abierta=3, pnl_unidad=2.0), "t_decision": T0 + 3 * H4, "t_salida": T0 + 6 * H4,
              "entrada": 103.0, "precio_plan": 103.0, "stop": 98.0}]
    r = VF.simular_cartera(pd.DataFrame(filas), m)
    assert r["operaciones"] == 2 and r["caida_max_cerrado_pct"] > 0
    assert r["caida_max_pct"] >= r["caida_max_cerrado_pct"] - 1e-12


def test_lo_demas_de_la_cartera_no_cambia(reg, monkeypatch):
    m = _mercado(reg, [100, 98, 96, 97, 99, 100, 100, 100])
    cands = pd.DataFrame([_fila(pnl_unidad=-1.0), {**_fila(), "t_decision": T0 + 7 * H4, "t_salida": T0 + 9 * H4}])
    nuevo = VF.simular_cartera(cands, m)
    monkeypatch.setattr(VF, "curva_mercado", lambda curva, *a: pd.Series([v for _, v in curva], dtype=float))
    viejo = VF.simular_cartera(cands, m)                            # como antes del 220: solo los cierres
    assert viejo["caida_max_pct"] == nuevo["caida_max_cerrado_pct"]
    for k in ("capital_final", "operaciones", "detenciones", "no_caben", "evaluadas", "liquidaciones"):
        assert viejo[k] == nuevo[k], k
    pd.testing.assert_frame_equal(viejo["_ops"], nuevo["_ops"])


def test_las_compuertas_no_miran_esta_caida():
    res = VF.ResultadoF1()
    base = VF.compuertas(res, {"riesgo_por_operacion_pct": 1, "capital_papel": 50}, 30.0, 98.9)
    res.capital = {"caida_max_pct": 99.0, "caida_max_cerrado_pct": 0.0}
    assert VF.compuertas(res, {"riesgo_por_operacion_pct": 1, "capital_papel": 50}, 30.0, 98.9) == base


def test_sin_operaciones_la_curva_es_el_capital_inicial(reg):
    m = _mercado(reg, [100] * 4)
    r = VF.simular_cartera(pd.DataFrame(), m)
    assert r["caida_max_pct"] == 0.0 and r["caida_max_cerrado_pct"] == 0.0
    assert VF.curva_mercado([(T0, 50.0)], pd.DataFrame(), 50.0, m).tolist() == [50.0]


def test_el_informe_dice_las_dos_caidas(reg, tmp_path):
    m = _mercado(reg, [100, 98, 96, 97, 99, 100, 100, 100])
    res = VF.ResultadoF1()
    res.capital = VF.simular_cartera(pd.DataFrame([_fila()]), m)
    texto = VF.informe(res, m, tmp_path / "V.md")
    k = res.capital
    assert (f"caída máxima {k['caida_max_pct']:.1f} % (con lo abierto a precio de marca cada 4 h; solo con lo cerrado: "
            f"0.0 %)") in texto
