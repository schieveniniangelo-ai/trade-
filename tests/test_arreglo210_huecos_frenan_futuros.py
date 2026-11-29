"""Arreglo 210 (DECISIÓN DE ÁNGELO del 23 nov 2026): los huecos de datos frenan las APERTURAS del papel de Futuros.

Antes los huecos de Futuros solo avisaban (arreglo 203). Ahora el papel de Futuros usa el mismo freno que Spot
(`calidad.revisar_velas`): si faltan más de `datos.max_huecos_pct` (1 %) de las velas de 4 h de una moneda de F1, de su
precio de marca o de las velas diarias de BTC del régimen, ese día NO se abre ninguna posición y el resumen lo dice. Una
serie vacía cuenta como 100 % y en la marca también cuentan las velas que faltan al final. Lo que protege lo abierto
(funding, liquidación, stop y cierres) sigue igual. `DP.cargar` y su `entradas_ok` no cambian (los avisos del 203 siguen
siendo solo avisos). Sin red.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

from apoyo_futuros import MS, ClienteFalso, Respuesta, escalones_verificados
from sobreviviente import calidad as CA
from sobreviviente import reglamento as RGL
from sobreviviente.futuros import cartera as C
from sobreviviente.futuros import cli as FC
from sobreviviente.futuros import config
from sobreviviente.futuros import datos_publicos as DP
from test_arreglo150_futuros_papel import _forzar_senal
from test_arreglo203_huecos_futuros import AHORA, ConHuecos

H4 = MS["4h"]
FIN = int(AHORA.timestamp() * 1000) // H4 * H4
FRENO = "⛔ Hoy F1 no abre posiciones"


@pytest.fixture
def activo(tmp_path, monkeypatch):
    """F1 en PAPEL de verdad (activo, escalones verificados y validación que pasa), con una señal forzada en SOL."""
    escalones_verificados(monkeypatch)
    monkeypatch.setattr(FC, "validacion_pasa", lambda r: True)
    _forzar_senal(monkeypatch)
    return RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos"), "futuros_papel.activo": True})


def _velas_fuera(n: int, dias_atras: int = 60) -> set[int]:
    t0 = FIN - dias_atras * MS["1d"]
    return {t0 + k * H4 for k in range(n)}


def _sol(out):
    return [f for f in out["senales"] if f["simbolo"] == "SOLUSDT"]


def test_huecos_de_velas_arriba_del_tope_no_abre_y_el_resumen_lo_dice(activo):
    # 10 de 900 velas de 4 h (150 días) = 1.1 % > 1 %
    out = FC.correr(activo, ConHuecos(activo, {("/v1/klines", "SOLUSDT"): _velas_fuera(10)}), AHORA)
    assert out["modo"] == "papel" and out["aperturas"] == []                     # antes: abría SOL
    (f,) = _sol(out)
    assert any(b.startswith("huecos de datos arriba del tope") for b in f["bloqueos"])
    (motivo,) = out["sin_aperturas_por_huecos"]
    assert motivo.startswith("faltan 10 velas de 4 h de SOLUSDT (1.1 % > 1 % de datos.max_huecos_pct)")
    L = FC.resumen(out)
    (linea,) = [x for x in L if x.startswith(FRENO)]
    assert "faltan 10 velas de 4 h de SOLUSDT" in linea and "Lo abierto sigue protegido" in linea
    assert any(x.startswith("⚠️ Huecos de datos de SOLUSDT: faltan 10 velas de 4 h") for x in L)   # el aviso del 203
    assert C.cargar_estado(activo, config.leer(activo))["posiciones"] == []


def test_un_hueco_de_marca_ya_pasa_el_tope_y_no_abre(activo):
    # la marca se baja de 10 días: 1 de 60 velas de 4 h = 1.7 % > 1 %
    out = FC.correr(activo, ConHuecos(activo, {("/v1/markPriceKlines", "XRPUSDT"): _velas_fuera(1, 3)}), AHORA)
    assert out["aperturas"] == []
    (motivo,) = out["sin_aperturas_por_huecos"]
    assert motivo.startswith("falta 1 vela de marca de 4 h de XRPUSDT (1.7 % > 1 %")


def test_marca_que_falta_al_final_tambien_cuenta(activo):
    # las últimas 2 velas de marca de BNB no llegaron: no son huecos «de en medio» (el 203 no las ve), pero son recientes
    out = FC.correr(activo, ConHuecos(activo, {("/v1/markPriceKlines", "BNBUSDT"): {FIN - H4, FIN - 2 * H4}}), AHORA)
    assert out["aperturas"] == []
    assert out["sin_aperturas_por_huecos"][0].startswith("faltan 2 velas de marca de 4 h de BNBUSDT")


class SinMarca(ClienteFalso):
    def _get(self, url, params=None, intentos=3):
        if url.endswith("/fapi/v1/markPriceKlines") and (params or {}).get("symbol") == "DOGEUSDT":
            self.urls.append(url)
            return Respuesta(200, [])
        return super()._get(url, params, intentos)


def test_marca_vacia_cuenta_como_100_por_ciento(activo):
    out = FC.correr(activo, SinMarca(activo, fin=AHORA), AHORA)
    assert out["aperturas"] == []
    assert out["sin_aperturas_por_huecos"] == ["no llegó ninguna vela de marca de 4 h de DOGEUSDT (100 % > 1 % de "
                                               "datos.max_huecos_pct)"]


def test_huecos_en_las_velas_diarias_de_btc_tambien_frenan(activo):
    t0 = FIN // MS["1d"] * MS["1d"] - 100 * MS["1d"]
    out = FC.correr(activo, ConHuecos(activo, {("/v1/klines", "BTCUSDT"): {t0, t0 + MS["1d"], t0 + 2 * MS["1d"]}}),
                    AHORA)
    assert out["aperturas"] == []
    assert out["sin_aperturas_por_huecos"][0].startswith("faltan 3 velas diarias de BTCUSDT (")


def test_abajo_del_tope_abre_normal(activo):
    out = FC.correr(activo, ConHuecos(activo, {("/v1/klines", "SOLUSDT"): _velas_fuera(5)}), AHORA)   # 0.6 %
    assert len(out["aperturas"]) == 1 and out["aperturas"][0]["simbolo"] == "SOLUSDT"
    assert out["sin_aperturas_por_huecos"] == []
    assert not any(x.startswith(FRENO) for x in FC.resumen(out))
    assert any(x.startswith("⚠️ Huecos de datos de SOLUSDT: faltan 5") for x in out["avisos"])     # sigue el aviso


def test_justo_en_el_tope_no_es_mas_de_y_abre(activo):
    assert 9 / 900 * 100 == 1.0                       # 9 de 900 = 1 % exacto: «más de 1 %» es estricto, como Spot
    out = FC.correr(activo, ConHuecos(activo, {("/v1/klines", "SOLUSDT"): _velas_fuera(9)}), AHORA)
    assert len(out["aperturas"]) == 1 and out["sin_aperturas_por_huecos"] == []


def test_sin_huecos_nada_cambia(activo):
    out = FC.correr(activo, ClienteFalso(activo, fin=AHORA), AHORA)
    assert len(out["aperturas"]) == 1 and out["sin_aperturas_por_huecos"] == []


def _con_posicion(reg, cli, stop_rel=None, liq=None):
    """Una posición LARGA de SOL abierta hace 3 velas (como el arreglo 150)."""
    cfg = config.leer(reg)
    v = DP.cargar(cli, cfg, AHORA).velas["SOLUSDT"]
    est = C.estado_nuevo(cfg)
    precio = float(v["close"].iloc[-4])
    stop = float(v["open"].iloc[-3]) * stop_rel if stop_rel else precio * 0.5
    t = C.T.Tamano(True, "cabe", 0.1, 7.0, 1, 7.0, 0.3, 0.4254, liq)
    pos = C.abrir(est, "SOLUSDT", "LARGO", precio, precio, stop, t, datetime.now(timezone.utc),
                  FC.F1.gestion(FC.F1.POR_DEFECTO), 0.05)
    pos["vela_abierta"] = v.index[-3].isoformat()
    est["ultima_vela"] = v.index[-4].isoformat()
    C.guardar_estado(reg, est)
    return v


def test_con_huecos_el_stop_de_lo_abierto_sigue(activo):
    cli = ConHuecos(activo, {("/v1/markPriceKlines", "XRPUSDT"): _velas_fuera(1, 3)})   # arriba del tope
    _con_posicion(activo, cli, stop_rel=0.998)        # el stop queda entre la apertura y el mínimo de la vela siguiente
    out = FC.correr(activo, cli, AHORA)
    assert out["sin_aperturas_por_huecos"]                                        # el freno está puesto…
    (c,) = [x for x in out["cierres"] if x["simbolo"] == "SOLUSDT"]
    assert c["motivo"].startswith("stop")                                         # …y el stop cerró igual
    assert out["aperturas"] == []
    est = C.cargar_estado(activo, config.leer(activo))
    assert est["posiciones"] == [] and len(est["cerradas"]) == 1


def test_con_huecos_la_liquidacion_de_lo_abierto_sigue(activo):
    cli = ConHuecos(activo, {("/v1/klines", "SOLUSDT"): _velas_fuera(10)})
    v = DP.cargar(cli, config.leer(activo), AHORA).velas["SOLUSDT"]
    _con_posicion(activo, cli, liq=float(v["low"].iloc[-3]) * 1.001)
    out = FC.correr(activo, cli, AHORA)
    assert out["sin_aperturas_por_huecos"]
    assert [x["motivo"] for x in out["cierres"] if x["simbolo"] == "SOLUSDT"] == ["liquidación"]


def test_modo_muestra_tambien_lo_dice(tmp_path, monkeypatch):
    _forzar_senal(monkeypatch)
    reg = RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos")})            # activo: false (hoy)
    out = FC.correr(reg, ConHuecos(reg, {("/v1/klines", "SOLUSDT"): _velas_fuera(10)}), AHORA)
    assert out["modo"] == "muestra" and out["sin_aperturas_por_huecos"]
    assert "bloqueada: huecos de datos arriba del tope" in "\n".join(FC.resumen(out))


def test_series_vacias_cuentan_como_100_por_ciento(tmp_path):
    reg = RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos")})
    cfg = config.leer(reg)
    d = DP.cargar(ClienteFalso(reg, fin=AHORA), cfg, AHORA)
    assert DP.freno_huecos(d, cfg, reg) == []
    d.btc1d = d.btc1d.iloc[0:0]
    d.velas["SOLUSDT"] = d.velas["SOLUSDT"].iloc[0:0]
    assert DP.freno_huecos(d, cfg, reg) == [
        "no llegó ninguna vela diaria de BTCUSDT (100 % > 1 % de datos.max_huecos_pct)",
        "no llegó ninguna vela de 4 h de SOLUSDT (100 % > 1 % de datos.max_huecos_pct)"]
    d.btc1d = None
    assert DP.freno_huecos(d, cfg, reg)[0].startswith("no llegó ninguna vela diaria de BTCUSDT")


def test_el_freno_es_el_mismo_que_el_de_spot():
    reg = RGL.cargar()
    assert CA.huecos_sobre_tope(reg, 10, 900) == (True, pytest.approx(10 / 9))
    assert CA.huecos_sobre_tope(reg, 9, 900) == (False, 1.0)
    assert CA.huecos_sobre_tope(reg, 0, 0) == (False, 0.0)
    # Spot (revisar_velas) da lo mismo con la misma cuenta: 2 de 101 velas diarias faltan = 1.98 % > 1 %
    idx = pd.date_range("2026-01-01", periods=101, freq="1D", tz="UTC").delete([10, 20])
    df = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0}, index=idx)
    rep = CA.revisar_velas(reg, df, "BTCUSDT", "1D")
    assert not rep.confiable and rep.huecos == 2 and rep.motivos == ["faltan 2 velas (2.0 %)"]
    rep = CA.revisar_velas(reg.copia_con({"datos.max_huecos_pct": 2.0}), df, "BTCUSDT", "1D")
    assert rep.confiable
