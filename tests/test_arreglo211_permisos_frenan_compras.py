"""Arreglo 211 (DECISIÓN DE ÁNGELO del 23 nov 2026): la ronda real no aprueba compras sin permisos válidos de la llave.

Antes (arreglo 206) registrar-permisos solo guardaba datos/real/permisos.json y doctor lo mostraba; la ronda real no lo
exigía. Ahora `compuertas_compra` frena las COMPRAS (y lo dice con ❌ Sin compras) si:
* no hay datos/real/permisos.json, no se lee o su fecha no se entiende o está en el futuro;
* no dice ok o sus campos guardados no pasan otra vez la revisión (retiros, Futuros, Margen, transferencias internas y
  universales y opciones en false; enableSpotAndMarginTrading en true);
* tiene más de 30 días.
Solo se frenan las compras: los cierres (stop ejecutado, salida), la venta urgente del BTC sin anotar y lo que
registrar-llenado --real anota siguen igual que con real.activo: false (arreglo 196). doctor dice el motivo con ⚠️.
Sin red ni llaves.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from sobreviviente import permisos as PM
from sobreviviente import real as RE
from sobreviviente import ronda_real as RR

from apoyo_real import AHORA, cuenta, permisos_buenos
from test_arreglo134_entradas_real import mundo  # noqa: F401 - fixture
from test_arreglo136_llenados_real import _llenar, compra  # noqa: F401 - fixture
from test_arreglo196_apagado_solo_compras import USDT_DESPUES, _con_posicion
from test_arreglo206_permisos import _doctor

OK_HORA = {"estado": "OK", "retraso_min": 2}
BIEN = {"ok": True, "errores": [], "diferencias": {}}
SIN_COMPRAS = "❌ Sin compras: "


def _boletos(r):
    return json.loads(RR.archivo_boletos(r, "2026-11-15").read_text(encoding="utf-8"))


def _compras(r):
    return [b for b in _boletos(r) if b["accion"] == "COMPRAR"]


def _ronda(mundo, capsys):
    r, _, foto, correr = mundo
    foto()
    capsys.readouterr()
    assert correr() == 0
    return r, capsys.readouterr().out


def _linea_sin_compras(salida):
    (x,) = [x for x in salida.splitlines() if x.startswith(SIN_COMPRAS) and "permisos" in x]
    return x


# ---------------------------------------------------------------------------- se niega a comprar
def test_sin_archivo_no_compra_y_dice_por_que(mundo, capsys):
    PM.ruta(mundo[0]).unlink()                       # el mundo en orden (arreglo 211) lo trae bueno
    r, salida = _ronda(mundo, capsys)
    assert _compras(r) == []                                                     # antes: salía el boleto de compra
    x = _linea_sin_compras(salida)
    assert "no hay registro de permisos de la llave de Binance (datos/real/permisos.json)" in x
    assert "registrar-permisos --archivo" in x


def test_archivo_de_mas_de_30_dias_no_compra(mundo, capsys):
    permisos_buenos(mundo[0], AHORA - timedelta(days=31))
    r, salida = _ronda(mundo, capsys)
    assert _compras(r) == []
    assert "más de 30 días" in _linea_sin_compras(salida)


def test_archivo_de_30_dias_justos_compra(mundo, capsys):
    permisos_buenos(mundo[0], AHORA - timedelta(days=30))
    r, salida = _ronda(mundo, capsys)
    assert len(_compras(r)) == 1 and "permisos" not in salida


@pytest.mark.parametrize("campo", PM.DEBEN_SER_FALSE)
def test_un_permiso_peligroso_en_true_no_compra(mundo, capsys, campo):
    permisos_buenos(mundo[0], **{campo: True})
    r, salida = _ronda(mundo, capsys)
    assert _compras(r) == []
    assert f"{campo} está en true" in _linea_sin_compras(salida)


def test_sin_spot_no_compra(mundo, capsys):
    permisos_buenos(mundo[0], enableSpotAndMarginTrading=False)
    r, salida = _ronda(mundo, capsys)
    assert _compras(r) == [] and "enableSpotAndMarginTrading está en false" in _linea_sin_compras(salida)


def _reescribir(r, **cambios):
    d = json.loads(PM.ruta(r).read_text(encoding="utf-8"))
    for k, v in cambios.items():
        if k in PM.DEBEN_SER_FALSE or k == PM.DEBE_SER_TRUE:
            d["campos"][k] = v
        else:
            d[k] = v
    PM.ruta(r).write_text(json.dumps(d), encoding="utf-8")


@pytest.mark.parametrize("cambios,texto", [
    ({"enableFutures": True}, "enableFutures está en true"),                  # dice ok pero el campo no pasa
    ({"ok": "true"}, "no están bien"),
    ({"fecha_utc": "ayer"}, "no se entiende"),
    ({"fecha_utc": (AHORA + timedelta(days=2)).isoformat()}, "en el futuro"),
])
def test_archivo_alterado_no_compra(mundo, capsys, cambios, texto):
    _reescribir(mundo[0], **cambios)
    r, salida = _ronda(mundo, capsys)
    assert _compras(r) == [] and texto in _linea_sin_compras(salida)


def test_archivo_danado_no_compra(mundo, capsys):
    PM.ruta(mundo[0]).write_text("{roto", encoding="utf-8")
    r, salida = _ronda(mundo, capsys)
    assert _compras(r) == [] and "no se puede leer" in _linea_sin_compras(salida)


def test_archivo_bueno_compra_normal(mundo, capsys):
    r, salida = _ronda(mundo, capsys)
    (b,) = _compras(r)
    assert b["boleto_id"].startswith("20261115-RA-COM-BTC-") and SIN_COMPRAS not in salida


def test_el_motivo_va_al_final_de_las_compuertas(mundo):
    r = mundo[0]
    assert RR.compuertas_compra(r, AHORA, OK_HORA, BIEN, RE.estado_nuevo(142.54, "")) == []
    PM.ruta(r).unlink()
    (m,) = RR.compuertas_compra(r, AHORA, OK_HORA, BIEN, RE.estado_nuevo(142.54, ""))
    assert m.startswith("no hay registro de permisos") and m.endswith("(arreglo 211).") and "→" in m
    malos = RR.compuertas_compra(r, AHORA, OK_HORA, BIEN, {**RE.estado_nuevo(1, ""), "detenido": True})
    assert "DETENIDA" in malos[0] and "permisos" in malos[-1]


def test_por_que_sin_compras(tmp_path):
    from apoyo_real import reg_real
    r = reg_real(tmp_path)
    assert PM.por_que_sin_compras(r, AHORA).startswith("no hay registro")
    permisos_buenos(r, AHORA)
    assert PM.por_que_sin_compras(r, AHORA) == ""
    assert PM.por_que_sin_compras(r, AHORA + timedelta(days=30)) == ""                 # 30 días justos: todavía vale
    assert "más de 30 días" in PM.por_que_sin_compras(r, AHORA + timedelta(days=30, seconds=1))
    assert "en el futuro" in PM.por_que_sin_compras(r, AHORA - timedelta(hours=1))


# ---------------------------------------------------------------------------- lo que protege sigue
def test_con_el_bloqueo_el_cierre_por_stop_ejecutado_sale(mundo, capsys):
    r, _, foto, correr = mundo
    PM.ruta(r).unlink()
    _con_posicion(r)
    foto(cuenta(usdt=USDT_DESPUES, btc=0.000009), [])            # el stop se ejecutó: sin órdenes y polvo
    assert correr() == 0
    (b,) = _boletos(r)
    assert b["accion"] == "CERRAR" and b["motivo"] == "STOP_EJECUTADO"


def test_con_el_bloqueo_la_venta_urgente_sale(mundo, capsys):
    r, _, foto, correr = mundo
    PM.ruta(r).unlink()
    foto(cuenta(usdt=133.44, btc=0.00013))                       # BTC que el estado no conoce
    assert correr() == 0
    (v,) = _boletos(r)
    assert v["accion"] == "CERRAR" and v["motivo"] == RE.MOTIVO_SIN_ANOTAR and v["urgente"] is True
    assert "permisos" in _linea_sin_compras(capsys.readouterr().out)


def test_con_el_bloqueo_la_compra_ya_hecha_y_su_stop_se_anotan(compra):
    r, b, _ = compra
    permisos_buenos(r, AHORA - timedelta(days=40))               # se venció después de la ronda
    ok, _ = _llenar(r, b, "COMPRA_LLENADA", orden_id=777, cantidad=0.00013, precio=70100.0, comision=0.00000013,
                    moneda_comision="BTC")
    assert ok
    ok, _ = _llenar(r, b, "STOP_PUESTO", orden_id=888, stop_id=b["id_stop"])
    assert ok and RE.cargar_estado(r)["posiciones"][0]["estado_stop"] == "ACTIVO"


# ---------------------------------------------------------------------------- doctor
def test_doctor_sin_archivo_dice_el_motivo(tmp_path, monkeypatch):
    from apoyo_real import reg_real
    _, texto = _doctor(reg_real(tmp_path), monkeypatch)
    assert "⚠️ Compras reales: la ronda real no las aprueba: no hay registro de permisos" in texto
    assert "ℹ️ Permisos de la llave de Binance: sin registrar" in texto                         # lo del 206 sigue


def test_doctor_con_permisos_vencidos_dice_el_motivo(tmp_path, monkeypatch):
    from apoyo_real import reg_real
    r = reg_real(tmp_path)
    permisos_buenos(r, datetime.now(timezone.utc) - timedelta(days=45))
    codigo, texto = _doctor(r, monkeypatch)
    assert "✅ Permisos de la llave de Binance: bien" in texto                                  # el contenido está bien…
    assert "⚠️ Compras reales: la ronda real no las aprueba: los permisos se registraron" in texto   # …pero viejos
    assert "más de 30 días" in texto


def test_doctor_con_permisos_buenos_no_agrega_nada(tmp_path, monkeypatch):
    from apoyo_real import reg_real
    r = reg_real(tmp_path)
    permisos_buenos(r, datetime.now(timezone.utc) - timedelta(days=1))
    _, texto = _doctor(r, monkeypatch)
    assert "Compras reales: la ronda real no las aprueba" not in texto
