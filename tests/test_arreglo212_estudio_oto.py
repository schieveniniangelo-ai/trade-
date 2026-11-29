"""Arreglo 212 (DECISIÓN DE ÁNGELO del 23 nov 2026): estudio de mandar compra y stop juntos con una orden OTO/OTOCO.

SOLO DOCUMENTACIÓN: PROPUESTAS.md (X3) estudia si conviene usar POST /api/v3/orderList/oto u /otoco de Binance Spot (con
los enlaces a la documentación oficial) en lugar de las dos órdenes de real.py:859-862, qué cambiaría en el boleto, en
registrar-llenado y en conciliar, qué pasa con la comisión en BTC o en BNB y los riesgos. Lo decide Ángelo. El código
no cambia: el boleto sigue trayendo la compra y el stop como dos órdenes y el paquete no arma órdenes en lista.
"""
from __future__ import annotations

from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def _seccion() -> str:
    texto = (RAIZ / "PROPUESTAS.md").read_text(encoding="utf-8")
    ini = texto.index("### X3. Arreglo 212:")
    fin = texto.find("\n### ", ini + 1)
    return texto[ini:fin if fin != -1 else None]


def test_propuestas_trae_el_estudio_con_la_documentacion_oficial():
    sec = _seccion()
    for frase in ("DECISIÓN DE ÁNGELO", "POST /api/v3/orderList/oto", "/otoco",
                  "https://developers.binance.com/docs/binance-spot-api-docs/rest-api/trading-endpoints",
                  "https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#order-list-oto",
                  "https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#order-list-otoco",
                  "real.py:859-862", "pendingQuantity", "commissionAsset", "BNB", "OPO",
                  "*Boleto*", "*registrar-llenado --real*", "*conciliar --real*", "**Riesgos y límites**",
                  "Solo documentación", "Nada de esto promete ganancias"):
        assert frase in sec, frase


def test_el_codigo_sigue_con_dos_ordenes():
    for arch in (RAIZ / "sobreviviente").rglob("*.py"):
        texto = arch.read_text(encoding="utf-8")
        assert "orderList" not in texto and "orden_oto" not in texto and "orden_opo" not in texto, arch
    real = (RAIZ / "sobreviviente" / "real.py").read_text(encoding="utf-8")
    assert '"orden_compra":' in real and '"orden_stop":' in real and '"orden_stop_comision_otra_moneda":' in real
    assert "por eso son dos órdenes (arreglo 165)" in real
