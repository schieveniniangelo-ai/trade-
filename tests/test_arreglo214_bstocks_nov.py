"""Arreglo 214 (DECISIÓN DE ÁNGELO del 29 nov 2026): 13 bStocks nuevas a `universo.excluir_bases`.

Binance listó más valores tokenizados (bStocks): ARTYB, FRHCB, IBITB, IGVB y SOXXB (aviso del 25 nov 2026) y EWJB,
EWTB, EWZB, EWZSB, IWMB, MELIB, NUB y ANTB (avisos del 18 y 19 nov 2026). Van a la lista fija para que queden fuera
aunque su firma de `permissionSets` no sea la de las demás (la detección por firma es una correlación observada, no algo
que Binance documente). `universo.py` no cambia. Versión del reglamento 2.0.3 → 2.0.4. Todo con exchangeInfo simulado,
sin red.
"""
from pathlib import Path

import pytest

from sobreviviente import reglamento as RGL
from sobreviviente import universo as U

RAIZ = Path(__file__).resolve().parent.parent
AVISO_25_NOV = ["ARTYB", "FRHCB", "IBITB", "IGVB", "SOXXB"]
AVISOS_18_19_NOV = ["EWJB", "EWTB", "EWZB", "EWZSB", "IWMB", "MELIB", "NUB", "ANTB"]
NUEVAS_214 = AVISO_25_NOV + AVISOS_18_19_NOV
ENLACE = "https://www.binance.com/en/support/announcement/94eb40096c2d44179a3e48fd4e5bf3d4"
# Firmas de permisos: la de las bStocks de la lista, la de la cripto y una tercera, distinta de las dos
FIRMA_B = [["SPOT", "TRD_GRP_004", "TRD_GRP_261"], ["MARGIN", "TRD_GRP_005"]]
FIRMA_CRIPTO = [["SPOT", "TRD_GRP_004", "TRD_GRP_015", "TRD_GRP_271"], ["MARGIN", "TRD_GRP_005"]]
FIRMA_OTRA = [["SPOT", "TRD_GRP_999"]]


def _par(base, firma):
    return {"symbol": f"{base}USDT", "baseAsset": base, "quoteAsset": "USDT", "status": "TRADING",
            "permissionSets": firma}


def _info(base_rara):
    """BTC y ETH con firma de cripto, dos bStocks de la lista con su firma y `base_rara` con una tercera firma."""
    pares = [_par(b, FIRMA_CRIPTO) for b in ("BTC", "ETH")] + [_par(b, FIRMA_B) for b in ("TSLAB", "SOXLB")]
    return {"symbols": pares + [_par(base_rara, FIRMA_OTRA)]}


def test_las_13_estan_en_la_lista_antes_de_bncb():
    lista = RGL.cargar().get("universo.excluir_bases")
    assert len(NUEVAS_214) == len(set(NUEVAS_214)) == 13
    assert len(lista) == len(set(lista)) == 118                    # 104 bStocks + BNCB + estas 13
    assert lista[-14:] == NUEVAS_214 + ["BNCB"]


def test_el_comentario_dice_las_fechas_y_el_aviso():
    texto = (RAIZ / "reglamento.yaml").read_text(encoding="utf-8")
    renglon_25 = next(x for x in texto.splitlines() if x.strip().startswith("ARTYB,"))
    renglon_18 = next(x for x in texto.splitlines() if x.strip().startswith("EWJB,"))
    assert "25 nov 2026" in renglon_25 and ENLACE in renglon_25
    assert "18 y 19 nov 2026" in renglon_18 and "arreglo 214" in renglon_18


@pytest.mark.parametrize("base", ["IBITB", "ANTB"])
def test_con_otra_firma_queda_fuera_por_la_lista(base):
    reg = RGL.cargar()
    info = _info(base)
    candidatos = U.simbolos_candidatos(reg, info)
    assert f"{base}USDT" not in candidatos
    assert "BTCUSDT" in candidatos and "ETHUSDT" in candidatos
    assert "TSLABUSDT" not in candidatos and "SOXLBUSDT" not in candidatos
    excluidas, raras = U.bstocks_detectadas(reg, info)
    assert base in excluidas and raras == []
    assert U.nombre_permitido(reg, f"{base}USDT", {base}, excluidas)[1].startswith("excluida por el reglamento")


@pytest.mark.parametrize("base", ["IBITB", "ANTB"])
def test_sin_la_lista_entraria_con_otra_firma(base):
    """Control: con la firma rara la detección no la atrapa; solo la lista la saca (antes del 214 entraba)."""
    reg = RGL.cargar()
    sin = reg.copia_con({"universo.excluir_bases": [b for b in reg.get("universo.excluir_bases") if b != base]})
    info = _info(base)
    assert f"{base}USDT" in U.simbolos_candidatos(sin, info)
    excluidas, raras = U.bstocks_detectadas(sin, info)
    assert base not in excluidas and raras == [f"{base}USDT"]          # solo se avisa como par raro


def test_version_y_cambios():
    assert RGL.cargar().version == "2.0.4"
    cambios = (RAIZ / "CAMBIOS.md").read_text(encoding="utf-8")
    seccion = cambios[cambios.index("## Reglamento 2.0.4"):]
    assert "Arreglo 214" in seccion and ENLACE in seccion
    assert all(b in seccion for b in NUEVAS_214)
