"""Arreglo 206: permisos de la llave de Binance que usa EJECUTOR (registrar-permisos). SOLO lee un archivo.

EJECUTOR guarda tal cual la respuesta de apiRestrictions de Binance (la consulta él por el conector de Binance; el
programa nunca tiene llaves ni llama a esa ruta) y corre `registrar-permisos --archivo <json>`. Aquí se
revisa que la llave solo pueda operar Spot: sin retiros, Futuros, Margen, transferencias internas o universales ni
opciones. Con `ipRestrict` false solo se avisa (se recomienda limitarla por IP). El resultado se guarda en
datos/real/permisos.json y doctor lo muestra con su fecha.
Arreglo 211 (DECISIÓN DE ÁNGELO del 23 nov 2026): la ronda real no aprueba COMPRAS si ese archivo falta, no se lee, no
pasa la revisión o tiene más de MAX_DIAS días (`por_que_sin_compras`). Solo se frenan las compras: ventas, stops y
ventas urgentes siguen igual.
Arreglo 215: también Portfolio Margin y FIX API (`DEBEN_SER_FALSE_SI_VIENEN`) deben estar en false; en true es un
problema como los demás (frena compras). Si la respuesta no trae el campo no es problema ni ⚠️: doctor solo lo dice con
ℹ️ (`renglon_info_doctor`) y las compras siguen.
"""
# La ruta de Binance es GET /sapi/v1/account/apiRestrictions; documentación oficial:
# https://developers.binance.com/docs/wallet/account/api-key-permission
# (va en comentario: el código del paquete no nombra rutas firmadas; ver tests/test_arreglo140_puerta_real.py)
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import archivos as AR
from .reglamento import Reglamento

ARCHIVO = "permisos.json"
DEBEN_SER_FALSE = ("enableWithdrawals", "enableFutures", "enableMargin", "enableInternalTransfer",
                   "permitsUniversalTransfer", "enableVanillaOptions")
# Arreglo 215: deben estar en false, pero si la respuesta no los trae (guardada antes o de una versión de Binance que no
# los manda) solo se informa con ℹ️ en doctor y no se frenan las compras.
DEBEN_SER_FALSE_SI_VIENEN = ("enablePortfolioMarginTrading", "enableFixApiTrade")
DEBE_SER_TRUE = "enableSpotAndMarginTrading"
RECOMENDADO_TRUE = "ipRestrict"
MAX_DIAS = 30                     # arreglo 211 (DECISIÓN DE ÁNGELO del 23 nov 2026): más viejo, no se aprueban compras
MARGEN_FUTURO = timedelta(minutes=5)   # una fecha más adelante que esto no se cree (relojes un poco distintos sí)


def ruta(reg: Reglamento) -> Path:
    return AR.carpeta_datos(reg) / "real" / ARCHIVO


def validar(datos: Any) -> tuple[list[str], list[str]]:
    """(problemas, avisos). Un campo que falta o que no es true/false de verdad es un problema, salvo los de
    DEBEN_SER_FALSE_SI_VIENEN: si no vienen no pasa nada aquí (arreglo 215; doctor lo dice con ℹ️)."""
    if not isinstance(datos, dict):
        return ["el archivo no es un objeto JSON con los permisos de la llave"], []
    problemas, avisos = [], []
    for campo in DEBEN_SER_FALSE:
        v = datos.get(campo)
        if not isinstance(v, bool):
            problemas.append(f"falta {campo} (o no es true/false)")
        elif v:
            problemas.append(f"{campo} está en true: debe ser false")
    for campo in DEBEN_SER_FALSE_SI_VIENEN:                     # arreglo 215
        if campo not in datos:
            continue
        v = datos[campo]
        if not isinstance(v, bool):
            problemas.append(f"{campo} no es true/false")
        elif v:
            problemas.append(f"{campo} está en true: debe ser false")
    v = datos.get(DEBE_SER_TRUE)
    if not isinstance(v, bool):
        problemas.append(f"falta {DEBE_SER_TRUE} (o no es true/false)")
    elif not v:
        problemas.append(f"{DEBE_SER_TRUE} está en false: debe ser true (la llave tiene que poder operar Spot)")
    if datos.get(RECOMENDADO_TRUE) is not True:
        avisos.append(f"{RECOMENDADO_TRUE} no está en true: se recomienda limitar la llave a la IP de la computadora "
                      f"(solo aviso)")
    return problemas, avisos


def registrar(reg: Reglamento, archivo: str | Path, ahora: datetime | None = None) -> dict[str, Any]:
    """Lee el JSON guardado, lo valida y guarda el resultado en datos/real/permisos.json (también si no pasa)."""
    archivo = Path(archivo)
    try:
        datos = json.loads(archivo.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        datos, problemas, avisos = None, [f"no pude leer {archivo.name} como JSON ({type(e).__name__})"], []
    else:
        problemas, avisos = validar(datos)
    campos = {k: datos.get(k) for k in (*DEBEN_SER_FALSE, DEBE_SER_TRUE, RECOMENDADO_TRUE)} \
        if isinstance(datos, dict) else {}
    if isinstance(datos, dict):     # arreglo 215: solo si vienen, para que por_que_sin_compras los revise otra vez
        campos.update({k: datos[k] for k in DEBEN_SER_FALSE_SI_VIENEN if k in datos})
    res = {"ok": not problemas, "problemas": problemas, "avisos": avisos, "archivo": archivo.name, "campos": campos,
           "fecha_utc": (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds")}
    AR.escribir_json_seguro(ruta(reg), res)
    return res


def por_que_sin_compras(reg: Reglamento, ahora: datetime | None = None) -> str:
    """Arreglo 211: por qué la ronda real NO puede aprobar compras por los permisos de la llave ("" = sí puede).

    Pide datos/real/permisos.json legible, con `ok` en true, con los campos guardados pasando otra vez la revisión (los
    seis peligrosos en false —y los dos del arreglo 215 si vienen— y enableSpotAndMarginTrading en true; así un archivo
    editado a mano no pasa) y con una fecha que se entienda, que no esté en el futuro y que no tenga más de MAX_DIAS días
    respecto de `ahora`."""
    arch = ruta(reg)
    if not arch.exists():
        return "no hay registro de permisos de la llave de Binance (datos/real/permisos.json)"
    try:       # sin la copia .bak de leer_json_seguro: un registro dañado nunca revive uno anterior (falla cerrada)
        d = json.loads(arch.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return "datos/real/permisos.json no se puede leer"
    if not isinstance(d, dict):
        return "datos/real/permisos.json no se puede leer"
    problemas = validar(d.get("campos"))[0] if d.get("ok") is True else (d.get("problemas") or ["no dice ok"])
    if problemas:
        return f"los permisos registrados no están bien ({'; '.join(str(p) for p in problemas)})"
    try:
        fecha = datetime.fromisoformat(str(d.get("fecha_utc")))
        if fecha.tzinfo is None:
            raise ValueError("sin zona")
    except (TypeError, ValueError):
        return "la fecha de datos/real/permisos.json no se entiende"
    ahora = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if fecha > ahora + MARGEN_FUTURO:
        return f"la fecha de datos/real/permisos.json está en el futuro ({fecha.isoformat()})"
    edad = ahora - fecha
    if edad > timedelta(days=MAX_DIAS):
        return (f"los permisos se registraron el {fecha.astimezone(timezone.utc):%Y-%m-%d} (hace "
                f"{edad.total_seconds() / 86400:.1f} días: más de {MAX_DIAS} días)")
    return ""


def renglon_doctor(reg: Reglamento) -> tuple[bool | None, str]:
    """(ok, texto) para doctor. ok None = sin registrar (solo informa, no cuenta como ❌)."""
    arch = ruta(reg)
    if not arch.exists():
        return None, ("ℹ️ Permisos de la llave de Binance: sin registrar (EJECUTOR guarda la respuesta de "
                      "apiRestrictions y corre registrar-permisos --archivo <json>)")
    try:
        d = AR.leer_json_seguro(arch)
        fecha = str(d["fecha_utc"])[:10]
        ok = d["ok"] is True
    except (AR.ArchivoDanado, OSError, KeyError, TypeError):
        return False, "Permisos de la llave de Binance: datos/real/permisos.json no se puede leer"
    if ok:
        extra = f" — ⚠️ {'; '.join(d.get('avisos') or [])}" if d.get("avisos") else ""
        return True, f"Permisos de la llave de Binance: bien (registrados el {fecha}){extra}"
    return False, f"Permisos de la llave de Binance: {'; '.join(d.get('problemas') or [])} (registrados el {fecha})"


def renglon_info_doctor(reg: Reglamento) -> str:
    """Arreglo 215: «ℹ️ …» si el registro guardado no trae alguno de DEBEN_SER_FALSE_SI_VIENEN. "" si los trae, si no
    hay registro o si no se puede leer (de eso ya habla renglon_doctor). Solo informa: no frena compras."""
    arch = ruta(reg)
    if not arch.exists():
        return ""
    try:
        campos = AR.leer_json_seguro(arch).get("campos")
    except (AR.ArchivoDanado, OSError, AttributeError):
        return ""
    if not isinstance(campos, dict) or not campos:
        return ""
    faltan = [k for k in DEBEN_SER_FALSE_SI_VIENEN if k not in campos]
    if not faltan:
        return ""
    return (f"ℹ️ Permisos de la llave de Binance: la respuesta guardada no trae {', '.join(faltan)} "
            f"({'debe' if len(faltan) == 1 else 'deben'} ser false; solo aviso, no frena compras)")
