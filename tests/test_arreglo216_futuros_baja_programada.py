"""Arreglo 216: futuros-papel no entra en un contrato que Binance programó quitar o que no está en TRADING.

En el exchangeInfo de Futuros cada contrato trae `status` y `deliveryDate`. Los perpetuos traen deliveryDate =
4133404800000 (2100-12-25 08:00 UTC); cuando Binance programa quitar uno, le pone la fecha de la baja. Ahora F1 bloquea
la ENTRADA si `status` no es TRADING o si `deliveryDate` existe y es menor que 4133404800000 («Binance programó quitar
{s} el {fecha UTC}: hoy no se entra»); una fecha que no se entiende también bloquea. Lo abierto no se cierra por esto:
funding, liquidación, stop y cierres siguen igual. Sin red.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from apoyo_futuros import ClienteFalso, escalones_verificados
from sobreviviente import reglamento as RGL
from sobreviviente.futuros import cartera as C
from sobreviviente.futuros import cli as FC
from sobreviviente.futuros import config
from test_arreglo150_futuros_papel import _forzar_senal
from test_arreglo203_huecos_futuros import AHORA

PERPETUO = 4133404800000
EN_3_DIAS = int((AHORA + timedelta(days=3)).timestamp() * 1000)          # 2026-11-23 12:00 UTC


class ConContrato(ClienteFalso):
    """El ClienteFalso, con campos cambiados en el exchangeInfo de Futuros: {símbolo: {campo: valor}} (None = quitar)."""

    def __init__(self, reg, cambios, fin=AHORA, **kw):
        super().__init__(reg, fin=fin, **kw)
        self.cambios = cambios

    def _get(self, url, params=None, intentos=3):
        r = super()._get(url, params, intentos)
        if url.endswith("/fapi/v1/exchangeInfo"):
            for s in r._cuerpo["symbols"]:
                for k, v in self.cambios.get(s["symbol"], {}).items():
                    if v is None:
                        s.pop(k, None)
                    else:
                        s[k] = v
        return r


@pytest.fixture
def activo(tmp_path, monkeypatch):
    """F1 en PAPEL de verdad (activo, escalones verificados y validación que pasa), con una señal forzada en SOL."""
    escalones_verificados(monkeypatch)
    monkeypatch.setattr(FC, "validacion_pasa", lambda r: True)
    _forzar_senal(monkeypatch)
    return RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos"), "futuros_papel.activo": True})


def _sol(out):
    (f,) = [f for f in out["senales"] if f["simbolo"] == "SOLUSDT"]
    return f


def test_bloqueos_baja_directo():
    assert FC.PERPETUO_MS == PERPETUO
    assert datetime.fromtimestamp(PERPETUO / 1000, timezone.utc) == datetime(2100, 12, 25, 8, tzinfo=timezone.utc)
    assert FC.bloqueos_baja("SOLUSDT", {"status": "TRADING", "deliveryDate": PERPETUO}) == []
    assert FC.bloqueos_baja("SOLUSDT", {"status": "TRADING"}) == []
    assert FC.bloqueos_baja("SOLUSDT", {"status": "TRADING", "deliveryDate": str(PERPETUO)}) == []   # texto numérico
    assert FC.bloqueos_baja("SOLUSDT", {"status": "TRADING", "deliveryDate": EN_3_DIAS}) == [
        "Binance programó quitar SOLUSDT el 2026-11-23 12:00 UTC: hoy no se entra"]
    assert FC.bloqueos_baja("SOLUSDT", {"status": "SETTLING", "deliveryDate": EN_3_DIAS}) == [
        "Binance tiene SOLUSDT en SETTLING (no en TRADING): hoy no se entra",
        "Binance programó quitar SOLUSDT el 2026-11-23 12:00 UTC: hoy no se entra"]
    imposible = -10 ** 18                                    # no cabe en una fecha: bloquea y dice el número
    assert FC.bloqueos_baja("SOLUSDT", {"status": "TRADING", "deliveryDate": imposible}) == [
        f"Binance programó quitar SOLUSDT el {imposible} ms: hoy no se entra"]


def test_con_delivery_date_normal_entra_igual(activo):
    out = FC.correr(activo, ConContrato(activo, {"SOLUSDT": {"deliveryDate": PERPETUO}}), AHORA)
    assert _sol(out)["bloqueos"] == []
    assert [a["simbolo"] for a in out["aperturas"]] == ["SOLUSDT"]


def test_sin_delivery_date_entra_como_hoy(activo):
    out = FC.correr(activo, ConContrato(activo, {}), AHORA)       # el exchangeInfo falso no trae deliveryDate
    assert _sol(out)["bloqueos"] == [] and len(out["aperturas"]) == 1


def test_con_delivery_date_cercano_queda_bloqueada(activo):
    out = FC.correr(activo, ConContrato(activo, {"SOLUSDT": {"deliveryDate": EN_3_DIAS}}), AHORA)
    f = _sol(out)
    assert f["bloqueos"] == ["Binance programó quitar SOLUSDT el 2026-11-23 12:00 UTC: hoy no se entra"]
    assert f["cabe"] is True and "abre" not in f                  # cabía: lo que la frena es la baja
    assert out["aperturas"] == [] and C.cargar_estado(activo, config.leer(activo))["posiciones"] == []
    assert any("bloqueada: Binance programó quitar SOLUSDT el 2026-11-23 12:00 UTC" in x for x in FC.resumen(out))


def test_con_delivery_date_ya_pasado_queda_bloqueada(activo):
    ayer = int((AHORA - timedelta(days=1)).timestamp() * 1000)
    out = FC.correr(activo, ConContrato(activo, {"SOLUSDT": {"deliveryDate": ayer}}), AHORA)
    assert _sol(out)["bloqueos"] == ["Binance programó quitar SOLUSDT el 2026-11-19 12:00 UTC: hoy no se entra"]
    assert out["aperturas"] == []


@pytest.mark.parametrize("status", ["SETTLING", "PENDING_TRADING"])
def test_sin_status_trading_queda_bloqueada(activo, status):
    out = FC.correr(activo, ConContrato(activo, {"SOLUSDT": {"status": status}}), AHORA)
    assert _sol(out)["bloqueos"] == [f"Binance tiene SOLUSDT en {status} (no en TRADING): hoy no se entra"]
    assert out["aperturas"] == []


def test_sin_status_queda_bloqueada(activo):
    out = FC.correr(activo, ConContrato(activo, {"SOLUSDT": {"status": None}}), AHORA)      # el campo no viene
    assert _sol(out)["bloqueos"] == ["exchangeInfo no dice el estado de SOLUSDT (status): hoy no se entra"]
    assert out["aperturas"] == []


@pytest.mark.parametrize("valor", ["pronto", 1.5e12, True])
def test_delivery_date_raro_queda_bloqueada(activo, valor):
    out = FC.correr(activo, ConContrato(activo, {"SOLUSDT": {"deliveryDate": valor}}), AHORA)
    (b,) = _sol(out)["bloqueos"]
    assert b == f"la fecha de baja de SOLUSDT en exchangeInfo (deliveryDate) no se entiende ({valor!r}): hoy no se entra"
    assert out["aperturas"] == []


def test_en_modo_muestra_tambien_lo_dice(tmp_path, monkeypatch):
    _forzar_senal(monkeypatch)
    reg = RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos")})        # activo: false (hoy)
    out = FC.correr(reg, ConContrato(reg, {"SOLUSDT": {"deliveryDate": EN_3_DIAS}}), AHORA)
    assert out["modo"] == "muestra"
    assert _sol(out)["bloqueos"] == ["Binance programó quitar SOLUSDT el 2026-11-23 12:00 UTC: hoy no se entra"]


def test_lo_abierto_no_se_cierra_por_la_baja(activo, monkeypatch):
    previa = FC.F1.senales

    def sin_salida_de_senal(ctx, p):          # con los datos sintéticos el régimen se voltea y F1 cerraría SOL solo
        s = previa(ctx, p)
        if ctx.simbolo == "SOLUSDT":
            s["salir_largo"] = False
        return s
    monkeypatch.setattr(FC.F1, "senales", sin_salida_de_senal)
    reg = activo.copia_con({"datos.cache_exchangeinfo_horas": 0})          # cada corrida pide exchangeInfo otra vez
    out1 = FC.correr(reg, ConContrato(reg, {}), AHORA)
    assert [a["simbolo"] for a in out1["aperturas"]] == ["SOLUSDT"]
    despues = AHORA + timedelta(hours=4)
    out2 = FC.correr(reg, ConContrato(reg, {"SOLUSDT": {"deliveryDate": EN_3_DIAS}}, fin=despues), despues)
    assert [p["simbolo"] for p in out2["posiciones"]] == ["SOLUSDT"]        # sigue abierta
    assert out2["cierres"] == [] and out2["aperturas"] == []
    assert [p["simbolo"] for p in C.cargar_estado(reg, config.leer(reg))["posiciones"]] == ["SOLUSDT"]
