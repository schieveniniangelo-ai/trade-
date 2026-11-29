"""Arreglo 213: un `.meses.json` cuyos datos ya no están en la caché no cuenta como caché (falla del arreglo 205).

Antes, si se borraban los datos guardados de una moneda (el .csv.gz) pero quedaba su `.meses.json`, `_completar` creía
que esos meses ya estaban: no los volvía a bajar, la serie quedaba vacía sin aviso y `meses_usados` (y la sección «Meses
de datos usados» de validar-futuros) decía que sí se usaron. Ahora solo cuentan como guardados los meses que tienen filas
de verdad en la caché; los demás se vuelven a bajar por el camino de siempre (cada zip con su .CHECKSUM) y el manifiesto
se reescribe con lo que hay. Sin red: data.binance.vision falso con zips armados en memoria (los del arreglo 205).
"""
from __future__ import annotations

import json

import pandas as pd

from sobreviviente import datos as D
from test_arreglo205_cache_futuros import _cliente, _servidor, _zips_pedidos

MESES = ["2024-01", "2024-02", "2024-03"]
DIAS = 31 + 29 + 31


def _checksums_pedidos(c, tipo: str) -> list[str]:
    return sorted(p.rsplit("-", 2)[-2] + "-" + p.rsplit("-", 1)[-1][:2]
                  for p in c.pedidos if p.endswith(".zip.CHECKSUM") and f"/{tipo}/" in p)


def _bajar_todo(tmp_path):
    c = _cliente(tmp_path, _servidor(MESES))
    D.actualizar_futuros(c, "BTCUSDT", "4h", "2024-01-01", "2024-03-31")
    D.actualizar_precio_marca(c, "BTCUSDT", "2024-01-01", "2024-03-31")
    return c


def _rutas(c):
    return (D.ruta_cache(c, "futuros", "4h", "BTCUSDT"), c.cache / "futuros" / "funding" / "BTCUSDT.csv.gz",
            D.ruta_marca(c, "BTCUSDT"))


def _usados(archivo) -> list[str]:
    return sorted(json.loads(D.ruta_manifiesto(archivo).read_text(encoding="utf-8"))["usados"])


def test_velas_y_funding_borrados_con_su_manifiesto_se_vuelven_a_bajar(tmp_path):
    c = _bajar_todo(tmp_path)
    velas, fund, _ = _rutas(c)
    velas.unlink()
    fund.unlink()
    assert D.ruta_manifiesto(velas).exists() and D.ruta_manifiesto(fund).exists()   # el manifiesto se quedó
    c2 = _cliente(tmp_path, _servidor(MESES))
    v, f = D.actualizar_futuros(c2, "BTCUSDT", "4h", "2024-01-01", "2024-03-31")
    assert _zips_pedidos(c2, "klines") == MESES and _zips_pedidos(c2, "fundingRate") == MESES   # antes: nada
    assert _checksums_pedidos(c2, "klines") == MESES and _checksums_pedidos(c2, "fundingRate") == MESES
    assert len(v) == DIAS * 6 and len(f) == DIAS * 3                                              # antes: vacías
    assert c2.meses_usados[("BTCUSDT", "velas 4h")] == MESES and c2.meses_usados[("BTCUSDT", "funding")] == MESES
    assert velas.exists() and fund.exists()


def test_marca_borrada_con_su_manifiesto_se_vuelve_a_bajar(tmp_path):
    c = _bajar_todo(tmp_path)
    _, _, marca = _rutas(c)
    marca.unlink()
    c2 = _cliente(tmp_path, _servidor(MESES))
    m = D.actualizar_precio_marca(c2, "BTCUSDT", "2024-01-01", "2024-03-31")
    assert _zips_pedidos(c2, "markPriceKlines") == MESES and _checksums_pedidos(c2, "markPriceKlines") == MESES
    assert len(m) == DIAS * 24 and c2.meses_usados[("BTCUSDT", "marca 1h")] == MESES


def test_si_falta_un_mes_en_la_cache_solo_se_baja_ese(tmp_path):
    c = _bajar_todo(tmp_path)
    velas, _, _ = _rutas(c)
    df = D.leer(velas)
    D.guardar(df[(df.index < pd.Timestamp("2024-02-01", tz="UTC")) | (df.index >= pd.Timestamp("2024-03-01", tz="UTC"))],
              velas)                                                       # febrero se perdió; el manifiesto lo lista
    c2 = _cliente(tmp_path, _servidor(MESES))
    v, _ = D.actualizar_futuros(c2, "BTCUSDT", "4h", "2024-01-01", "2024-03-31")
    assert _zips_pedidos(c2, "klines") == ["2024-02"] and _zips_pedidos(c2, "fundingRate") == []
    assert len(v) == DIAS * 6 and v.index.is_unique and v.index.is_monotonic_increasing


def test_si_no_se_puede_volver_a_bajar_no_se_lista(tmp_path):
    c = _bajar_todo(tmp_path)
    _, _, marca = _rutas(c)
    marca.unlink()
    c2 = _cliente(tmp_path, _servidor(MESES, malos={"2024-02"}))          # febrero llega con checksum malo
    m = D.actualizar_precio_marca(c2, "BTCUSDT", "2024-01-01", "2024-03-31")
    assert len(m) == (31 + 31) * 24
    assert c2.meses_usados[("BTCUSDT", "marca 1h")] == ["2024-01", "2024-03"]     # antes: los 3 y la serie vacía
    assert _usados(marca) == ["2024-01", "2024-03"]                                # el manifiesto queda fiel
    assert any("2024-02" in a and "SHA256 no cuadra" in a for a in c2.avisos_checksum)


def test_sin_red_y_sin_datos_el_manifiesto_ya_no_miente(tmp_path):
    c = _bajar_todo(tmp_path)
    velas, _, _ = _rutas(c)
    velas.unlink()
    c2 = _cliente(tmp_path, {})                                             # data.binance.vision no tiene nada (404)
    v, _ = D.actualizar_futuros(c2, "BTCUSDT", "4h", "2024-01-01", "2024-03-31")
    assert v.empty
    assert c2.meses_usados[("BTCUSDT", "velas 4h")] == []                  # antes: los 3 meses
    assert _usados(velas) == []
    assert c2.meses_usados[("BTCUSDT", "funding")] == MESES                # el funding sí sigue en la caché


def test_el_informe_no_lista_meses_que_no_estan(tmp_path):
    from sobreviviente import reglamento as RGL
    from sobreviviente.futuros import config
    from sobreviviente.futuros import validar as VF
    from test_arreglo203_huecos_futuros import Historico
    reg = RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos"), "backtest.fin": "2024-04-30"})
    cfg = config.leer(reg)
    VF.cargar_mercado(reg, Historico(reg, set()), cfg, inicio="2024-01-01", fin="2024-04-30")     # todo en caché
    cli = Historico(reg, {("SOLUSDT", "2024-02")})                          # al volver a bajar, febrero da 404
    D.ruta_cache(cli, "futuros", "4h", "SOLUSDT").unlink()                  # se borran las velas; queda .meses.json
    m = VF.cargar_mercado(reg, cli, cfg, inicio="2024-01-01", fin="2024-04-30")
    assert m.huecos["SOLUSDT"]["meses_usados"]["velas 4h"] == ["2024-01", "2024-03", "2024-04"]
    assert not m.velas["SOLUSDT"].empty
    texto = VF.informe(VF.ResultadoF1(avisos=list(m.avisos)), m, tmp_path / "V.md")
    sec = texto[texto.index("## Meses de datos usados"):]
    assert "| SOLUSDT | 2024-01 a 2024-04 (3 meses; falta 2024-02) |" in sec     # antes: «(4 meses)» con la serie vacía
