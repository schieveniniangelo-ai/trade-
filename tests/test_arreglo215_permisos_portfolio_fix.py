"""Arreglo 215: la llave de Binance tampoco puede tener Portfolio Margin ni FIX API para operar.

registrar-permisos (arreglo 206) revisa también `enablePortfolioMarginTrading` y `enableFixApiTrade` de la respuesta de
apiRestrictions: deben venir en false. En true (o con un valor que no es true/false de verdad) es un problema como los
demás: el registro no dice ok y la ronda real no aprueba COMPRAS (arreglo 211). Si la respuesta NO trae el campo
(guardada antes o de una versión de Binance que no lo manda) no es problema ni ⚠️: doctor solo lo dice con ℹ️ y las
compras siguen. Un datos/real/permisos.json registrado antes del 215 sigue sirviendo. Sin red ni llaves.
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from sobreviviente import archivos as AR
from sobreviviente import permisos as PM
from sobreviviente import real as RE
from sobreviviente import ronda_real as RR

from apoyo_real import AHORA, PERMISOS_BUENOS, reg_real
from test_arreglo134_entradas_real import mundo  # noqa: F401 - fixture
from test_arreglo206_permisos import _doctor
from test_arreglo211_permisos_frenan_compras import BIEN, OK_HORA, SIN_COMPRAS, _compras, _linea_sin_compras, _ronda

NUEVOS = ("enablePortfolioMarginTrading", "enableFixApiTrade")
# La respuesta completa de una llave que solo opera Spot, como la manda Binance hoy (enableFixReadOnly no se revisa)
COMPLETA = {**PERMISOS_BUENOS, "enableFixApiTrade": False, "enableFixReadOnly": True}
INFO = "ℹ️ Permisos de la llave de Binance: la respuesta guardada no trae "
FALTA_UNO = [("enablePortfolioMarginTrading",), ("enableFixApiTrade",), NUEVOS]


def _sin(*campos):
    return {k: v for k, v in COMPLETA.items() if k not in campos}


def _registrar(r, datos, fecha=None):
    """Como EJECUTOR: guarda la respuesta tal cual y corre registrar-permisos (por defecto, una hora antes de AHORA)."""
    archivo = Path(AR.carpeta_datos(r)).parent / "entrada" / "apiRestrictions.json"
    archivo.parent.mkdir(parents=True, exist_ok=True)
    archivo.write_text(json.dumps(datos), encoding="utf-8")
    return PM.registrar(r, archivo, fecha or AHORA - timedelta(hours=1))


def _compuertas(r):
    return RR.compuertas_compra(r, AHORA, OK_HORA, BIEN, RE.estado_nuevo(142.54, ""))


def _ayer():
    return datetime.now(timezone.utc) - timedelta(days=1)


# ---------------------------------------------------------------------------- en true: frena compras
@pytest.mark.parametrize("campo", NUEVOS)
def test_campo_en_true_es_problema_y_frena_compras(tmp_path, campo):
    assert PM.DEBEN_SER_FALSE_SI_VIENEN == NUEVOS and len(PM.DEBEN_SER_FALSE) == 6     # los seis del 206 no cambian
    r = reg_real(tmp_path)
    res = _registrar(r, {**COMPLETA, campo: True})
    assert not res["ok"] and res["problemas"] == [f"{campo} está en true: debe ser false"] and res["avisos"] == []
    assert res["campos"][campo] is True
    assert f"{campo} está en true: debe ser false" in PM.por_que_sin_compras(r, AHORA)
    (motivo,) = _compuertas(r)
    assert motivo.startswith("los permisos registrados no están bien") and campo in motivo


@pytest.mark.parametrize("campo", NUEVOS)
def test_campo_en_true_la_ronda_real_no_compra(mundo, capsys, campo):
    _registrar(mundo[0], {**COMPLETA, campo: True})
    r, salida = _ronda(mundo, capsys)
    assert _compras(r) == []
    assert f"{campo} está en true" in _linea_sin_compras(salida)


@pytest.mark.parametrize("campo", NUEVOS)
def test_campo_en_true_doctor_lo_marca(tmp_path, monkeypatch, campo):
    r = reg_real(tmp_path)
    _registrar(r, {**COMPLETA, campo: True}, _ayer())
    codigo, texto = _doctor(r, monkeypatch)
    assert codigo == 1
    assert f"❌ Permisos de la llave de Binance: {campo} está en true: debe ser false (registrados el " in texto
    assert (f"⚠️ Compras reales: la ronda real no las aprueba: los permisos registrados no están bien ({campo} está "
            f"en true") in texto
    assert INFO not in texto


@pytest.mark.parametrize("campo", NUEVOS)
@pytest.mark.parametrize("valor", ["false", None, 0])
def test_valor_que_no_es_true_false_es_problema(tmp_path, campo, valor):
    r = reg_real(tmp_path)
    res = _registrar(r, {**COMPLETA, campo: valor})              # texto, null o número: no se adivina
    assert not res["ok"] and res["problemas"] == [f"{campo} no es true/false"]
    assert f"{campo} no es true/false" in PM.por_que_sin_compras(r, AHORA)


@pytest.mark.parametrize("campo", NUEVOS)
def test_registro_editado_a_mano_frena(tmp_path, campo):
    r = reg_real(tmp_path)
    assert _registrar(r, COMPLETA)["ok"]
    d = json.loads(PM.ruta(r).read_text(encoding="utf-8"))
    d["campos"][campo] = True                                     # sigue diciendo ok, pero el campo no pasa
    PM.ruta(r).write_text(json.dumps(d), encoding="utf-8")
    assert f"{campo} está en true" in PM.por_que_sin_compras(r, AHORA)


# ---------------------------------------------------------------------------- ausente: solo ℹ️ en doctor
@pytest.mark.parametrize("faltan", FALTA_UNO)
def test_campo_ausente_solo_informa_y_no_frena(tmp_path, faltan):
    r = reg_real(tmp_path)
    res = _registrar(r, _sin(*faltan))
    assert res["ok"] and res["problemas"] == [] and res["avisos"] == []          # ni problema ni ⚠️
    assert not set(faltan) & set(res["campos"])                                   # no se guarda lo que no vino
    assert PM.por_que_sin_compras(r, AHORA) == "" and _compuertas(r) == []
    assert PM.renglon_info_doctor(r) == (INFO + ", ".join(faltan) + (" (debe" if len(faltan) == 1 else " (deben")
                                         + " ser false; solo aviso, no frena compras)")


def test_campo_ausente_doctor_solo_lo_dice_con_info(tmp_path, monkeypatch):
    r = reg_real(tmp_path)
    _registrar(r, _sin("enableFixApiTrade"), _ayer())
    _, texto = _doctor(r, monkeypatch)
    assert "✅ Permisos de la llave de Binance: bien (registrados el " in texto
    assert f"{INFO}enableFixApiTrade (debe ser false; solo aviso, no frena compras)" in texto
    assert "❌ Permisos" not in texto and "Compras reales: la ronda real no las aprueba" not in texto


def test_campos_ausentes_la_ronda_real_compra(mundo, capsys):
    _registrar(mundo[0], _sin(*NUEVOS))
    r, salida = _ronda(mundo, capsys)
    (b,) = _compras(r)
    assert b["boleto_id"].startswith("20261115-RA-COM-BTC-") and SIN_COMPRAS not in salida


def test_registro_de_antes_del_215_sigue_sirviendo(tmp_path):
    """Un permisos.json del 206/211 no guardaba estos campos en `campos`: no frena y doctor dice ℹ️ con los dos."""
    r = reg_real(tmp_path)
    _registrar(r, COMPLETA)
    d = json.loads(PM.ruta(r).read_text(encoding="utf-8"))
    for campo in NUEVOS:
        d["campos"].pop(campo)
    PM.ruta(r).write_text(json.dumps(d), encoding="utf-8")
    assert PM.por_que_sin_compras(r, AHORA) == "" and _compuertas(r) == []
    assert PM.renglon_info_doctor(r).startswith(f"{INFO}enablePortfolioMarginTrading, enableFixApiTrade (deben")


def test_sin_registro_o_ilegible_no_hay_info(tmp_path):
    r = reg_real(tmp_path)
    assert PM.renglon_info_doctor(r) == ""                       # sin registrar: de eso habla renglon_doctor
    archivo = tmp_path / "roto.json"
    archivo.write_text("{roto", encoding="utf-8")
    assert PM.registrar(r, archivo)["campos"] == {}
    assert PM.renglon_info_doctor(r) == ""                       # no se leyó la respuesta: ya sale ❌
    PM.ruta(r).write_text("[1, 2]", encoding="utf-8")
    assert PM.renglon_info_doctor(r) == ""


# ---------------------------------------------------------------------------- en false: pasa sin nada
def test_campos_en_false_pasan_sin_info(tmp_path, monkeypatch):
    r = reg_real(tmp_path)
    res = _registrar(r, COMPLETA, _ayer())
    assert res["ok"] and res["problemas"] == [] and res["avisos"] == []
    assert {k: res["campos"][k] for k in NUEVOS} == {k: False for k in NUEVOS}
    assert "enableFixReadOnly" not in res["campos"]                                  # ese no se revisa
    assert PM.renglon_info_doctor(r) == ""
    _, texto = _doctor(r, monkeypatch)
    assert "✅ Permisos de la llave de Binance: bien" in texto and INFO not in texto
    assert "Compras reales: la ronda real no las aprueba" not in texto


def test_campos_en_false_la_ronda_real_compra(mundo, capsys):
    _registrar(mundo[0], COMPLETA)
    r, salida = _ronda(mundo, capsys)
    (b,) = _compras(r)
    assert b["boleto_id"].startswith("20261115-RA-COM-BTC-") and SIN_COMPRAS not in salida
