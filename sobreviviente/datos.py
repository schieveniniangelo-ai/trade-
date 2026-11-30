"""Descarga de datos públicos de Binance (sin llaves) y caché local.

- Spot: API principal; si responde 451/403 (bloqueo por región) o falla, usa el respaldo oficial.
- Futuros: API `fapi`; si no se puede, los históricos oficiales de data.binance.vision.
- Históricos: se guardan en `datos/cache/` como CSV comprimido y se actualizan por partes.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import requests

from .reglamento import Reglamento

log = logging.getLogger("sobreviviente.datos")

COLUMNAS = ["open_time", "open", "high", "low", "close", "volume", "close_time", "quote_volume",
            "trades", "taker_base", "taker_quote", "ignore"]
MS_POR_INTERVALO = {"1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


class ErrorDatos(Exception):
    """No se pudieron obtener datos confiables."""


# Arreglo 218: la lista blanca de la API de Futuros vive en el cliente: `ClienteBinance.futuros` revisa la URL final
# ANTES de pedir nada. Solo GET públicos, sin llaves. F1 (futuros/datos_publicos.py) usa RUTAS_F1 y lo vuelve a revisar
# con `_pedir` (más estricto: F1 no puede pedir las de ESTELA).
HOST_FUTUROS = "fapi.binance.com"
RUTAS_F1 = ("/fapi/v1/klines", "/fapi/v1/markPriceKlines", "/fapi/v1/fundingRate", "/fapi/v1/premiumIndex",
            "/fapi/v1/fundingInfo", "/fapi/v1/exchangeInfo", "/fapi/v1/ticker/24hr", "/fapi/v1/ping")
# Las 5 rutas GET públicas que ESTELA (estela.py y estela_vivo.py) ya usa; ninguna más.
RUTAS_ESTELA = ("/futures/data/topLongShortAccountRatio", "/futures/data/topLongShortPositionRatio",
                "/futures/data/globalLongShortAccountRatio", "/futures/data/takerlongshortRatio",
                "/futures/data/openInterestHist")


class RutaNoPermitida(Exception):
    """Arreglo 208/218: una llamada a una ruta de Futuros fuera de la lista blanca. Se lanza ANTES de llamar a la red. No
    hereda de ErrorDatos a propósito: no es un dato que falló sino un error del programa, y nadie la convierte en aviso."""


def ruta_futuros_permitida(url: str) -> bool:
    """Arreglo 218: ¿la URL final es un GET público de la lista blanca de Futuros (F1 o ESTELA) en fapi.binance.com?"""
    from urllib.parse import urlparse
    u = urlparse(url)
    return u.scheme == "https" and u.hostname == HOST_FUTUROS and u.path in RUTAS_F1 + RUTAS_ESTELA


class ChecksumMalo(ErrorDatos):
    """Arreglo 205: un zip de data.binance.vision no cuadra con su .CHECKSUM (o no llegó el .CHECKSUM): no se usa."""


class ClienteBinance:
    """Cliente mínimo de datos públicos de Binance, con respaldo automático."""

    def __init__(self, reg: Reglamento, timeout: float = 20.0):
        self.reg = reg
        self.timeout = timeout
        self.sesion = requests.Session()
        self.sesion.headers["User-Agent"] = "sobreviviente-pro/1.0"
        # Las descargas usan hasta 16 hilos: el depósito de conexiones debe alcanzar para todos.
        adaptador = requests.adapters.HTTPAdapter(pool_connections=16, pool_maxsize=16)
        self.sesion.mount("https://", adaptador)
        d = reg.datos["datos"]
        self.urls_spot = [d["url_principal"], d["url_respaldo"]]
        self.url_futuros = d["url_futuros"]
        self.url_hist = d["url_historicos"]
        self._spot_bloqueado = False
        self.futuros_disponible: bool | None = None
        # Copias viejas usadas porque no se pudo actualizar (la ronda las reporta; > 48 h = MODO SEGURO)
        self.avisos_copias: list[str] = []
        self.edad_copia_max_h: float = 0.0
        # Arreglo 203: meses que data.binance.vision no tenía (404) en la descarga histórica: (símbolo, tipo, mes).
        # Solo se anotan para avisar; esos meses se siguen saltando como antes.
        self.meses_sin_archivo: list[tuple[str, str, str]] = []
        self.carpeta = Path(reg.get("datos.carpeta", "datos"))
        if not self.carpeta.is_absolute() and reg.ruta is not None:
            self.carpeta = reg.ruta.parent / self.carpeta
        self.cache = self.carpeta / "cache"

    # ------------------------------------------------------------------ HTTP
    def _get(self, url: str, params: dict[str, Any] | None = None, intentos: int = 3) -> requests.Response:
        ultimo: Exception | None = None
        for i in range(intentos):
            try:
                r = self.sesion.get(url, params=params, timeout=self.timeout)
                if r.status_code == 429 or r.status_code == 418:
                    espera = int(r.headers.get("Retry-After", "5"))
                    log.warning("Binance pide esperar %s s (límite de peticiones)", espera)
                    time.sleep(min(espera, 60))
                    continue
                return r
            except requests.RequestException as e:
                ultimo = e
                time.sleep(1.5 * (i + 1))
        raise ErrorDatos(f"No pude conectarme a {url}: {ultimo}")

    def spot(self, ruta: str, params: dict[str, Any] | None = None) -> Any:
        """GET a la API de Spot, cambiando al respaldo si la principal está bloqueada."""
        urls = self.urls_spot[1:] if self._spot_bloqueado else self.urls_spot
        errores = []
        for base in urls:
            try:
                r = self._get(base + ruta, params)
            except ErrorDatos as e:
                errores.append(str(e))
                continue
            if r.status_code in (451, 403):
                log.info("%s bloqueado por región (%s); uso el respaldo", base, r.status_code)
                if base == self.urls_spot[0]:
                    self._spot_bloqueado = True
                errores.append(f"{base}: {r.status_code}")
                continue
            if r.status_code != 200:
                errores.append(f"{base}: {r.status_code} {r.text[:200]}")
                continue
            try:
                return r.json()
            except ValueError:   # respondió 200 pero con algo que no es JSON (página de error, respuesta cortada)
                errores.append(f"{base}: la respuesta no es JSON")
                continue
        raise ErrorDatos("No pude obtener datos de Spot: " + " | ".join(errores))

    def futuros(self, ruta: str, params: dict[str, Any] | None = None) -> Any:
        """GET a la API pública de Futuros. Lanza ErrorDatos si está bloqueada."""
        url = self.url_futuros + ruta
        if not ruta_futuros_permitida(url):           # Arreglo 218: antes de pedir nada (ni recordar un bloqueo)
            raise RutaNoPermitida(f"La ruta {url} no está en la lista blanca de Futuros (RUTAS_F1 y RUTAS_ESTELA de "
                                  f"datos.py; solo GET públicos de {HOST_FUTUROS}): no se llamó a la red.")
        if self.futuros_disponible is False:
            raise ErrorDatos("La API de Futuros no está disponible desde esta computadora.")
        r = self._get(url, params)
        if r.status_code in (451, 403):
            self.futuros_disponible = False
            raise ErrorDatos(f"La API de Futuros respondió {r.status_code} (bloqueo por región).")
        if r.status_code != 200:
            raise ErrorDatos(f"Futuros respondió {r.status_code}: {r.text[:200]}")
        try:
            datos = r.json()
        except ValueError:
            raise ErrorDatos("Futuros respondió algo que no es JSON")
        self.futuros_disponible = True
        return datos

    # --------------------------------------------------------- exchangeInfo
    def exchange_info(self, mercado: str = "SPOT", forzar: bool = False) -> dict[str, Any]:
        """Reglas del exchange. Caché de `cache_exchangeinfo_horas` (1 día por defecto)."""
        self.cache.mkdir(parents=True, exist_ok=True)
        archivo = self.cache / f"exchangeinfo_{mercado.lower()}.json"
        horas = float(self.reg.get("datos.cache_exchangeinfo_horas", 24))
        from .archivos import ArchivoDanado, escribir_json_seguro, leer_json_seguro
        if archivo.exists() and not forzar:
            edad = (time.time() - archivo.stat().st_mtime) / 3600
            if edad < horas:
                try:
                    return leer_json_seguro(archivo)
                except ArchivoDanado:
                    pass  # la copia guardada no sirve: se pide de nuevo a Binance
        try:
            datos = self.spot("/api/v3/exchangeInfo") if mercado == "SPOT" else self.futuros("/fapi/v1/exchangeInfo")
        except ErrorDatos:
            if archivo.exists():
                log.warning("No pude actualizar exchangeInfo de %s; uso la copia guardada", mercado)
                self.anotar_copia(f"las reglas de Binance de {mercado} (exchangeInfo)", archivo.stat().st_mtime)
                return leer_json_seguro(archivo)
            raise
        escribir_json_seguro(archivo, datos, indent=None)
        return datos

    def anotar_copia(self, que: str, marca_tiempo: float) -> None:
        """Registra que se usó una copia guardada (no actualizada) y qué tan vieja es."""
        edad_h = max(0.0, (time.time() - marca_tiempo) / 3600)
        fecha = datetime.fromtimestamp(marca_tiempo, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        self.avisos_copias.append(f"se usó una copia de {fecha} de {que}; no está al día")
        self.edad_copia_max_h = max(self.edad_copia_max_h, edad_h)

    # ---------------------------------------------------------------- velas
    def velas_api(self, simbolo: str, intervalo: str, inicio_ms: int, fin_ms: int | None = None,
                  mercado: str = "SPOT") -> pd.DataFrame:
        """Velas desde la API (paginando de 1000 en 1000). Solo velas ya CERRADAS."""
        filas: list[list[Any]] = []
        paso = MS_POR_INTERVALO[intervalo]
        ahora_ms = int(time.time() * 1000)
        fin_ms = fin_ms or ahora_ms
        cursor = inicio_ms
        while cursor < fin_ms:
            params = {"symbol": simbolo, "interval": intervalo, "startTime": cursor, "limit": 1000}
            datos = self.spot("/api/v3/klines", params) if mercado == "SPOT" else \
                self.futuros("/fapi/v1/klines", {**params, "limit": 1500})
            if not datos:
                break
            filas.extend(datos)
            ultimo = int(datos[-1][0])
            if ultimo + paso <= cursor:
                break
            cursor = ultimo + paso
            if len(datos) < 2:
                break
        df = a_dataframe(filas)
        if df.empty:
            return df
        # Quitar la vela que todavía no cierra.
        df = df[df["close_time"] < pd.Timestamp(ahora_ms, unit="ms", tz="UTC")]
        return df[df.index < pd.Timestamp(fin_ms, unit="ms", tz="UTC")]

    def zip_historico(self, ruta: str) -> pd.DataFrame | None:
        """Descarga un .zip mensual de data.binance.vision. None si no existe."""
        r = self._get(f"{self.url_hist}/{ruta}")
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise ErrorDatos(f"Históricos respondieron {r.status_code} para {ruta}")
        self._verificar_checksum(ruta, r.content)
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            nombre = z.namelist()[0]
            crudo = z.read(nombre).decode()
        return pd.read_csv(io.StringIO(crudo), header=None)

    def _verificar_checksum(self, ruta: str, contenido: bytes) -> None:
        """Arreglo 205: compara el SHA256 del zip con su .CHECKSUM («<sha256>  <archivo>»). Si no cuadra, o el .CHECKSUM
        no llega o no se lee, avisa (log y `avisos_checksum`) y lanza ChecksumMalo: ese mes no se usa."""
        sha = hashlib.sha256(contenido).hexdigest()
        esperado = ""
        try:
            rc = self._get(f"{self.url_hist}/{ruta}.CHECKSUM")
            if rc.status_code == 200:
                partes = (rc.content or b"").decode("ascii", "replace").split()
                esperado = partes[0].strip().lower() if partes else ""
        except ErrorDatos:
            esperado = ""
        if esperado == sha:
            self.__dict__.setdefault("sha_zips", {})[ruta] = sha
            return
        motivo = ("el SHA256 no cuadra con su .CHECKSUM" if len(esperado) == 64
                  else "no llegó su .CHECKSUM o no se puede leer")
        aviso = f"⚠️ {ruta}: {motivo}; no se usó (data.binance.vision)."
        log.warning(aviso)
        self.__dict__.setdefault("avisos_checksum", []).append(aviso)
        raise ChecksumMalo(aviso)

    def _zip_mes(self, simbolo: str, tipo: str, mes: str, ruta: str) -> pd.DataFrame | None:
        """Un zip mensual: anota el mes usado, el 404 (Arreglo 203) o nada si se rechazó por checksum (Arreglo 205)."""
        try:
            df = self.zip_historico(ruta)
        except ChecksumMalo:
            return None
        if df is None:
            self._mes_sin_archivo(simbolo, tipo, mes)
            return None
        self.__dict__.setdefault("meses_bajados", {}).setdefault((simbolo, tipo), {})[mes] = \
            self.__dict__.get("sha_zips", {}).get(ruta, "")
        return df

    def _mes_sin_archivo(self, simbolo: str, tipo: str, mes: str) -> None:
        """Arreglo 203: anota un mes que no llegó (404). Funciona aunque el cliente se haya armado sin __init__."""
        self.__dict__.setdefault("meses_sin_archivo", []).append((simbolo, tipo, mes))

    def velas_futuros_historicas(self, simbolo: str, intervalo: str, meses: list[str]) -> pd.DataFrame:
        """Velas de Futuros USDⓈ-M desde los archivos mensuales oficiales."""
        partes = []
        for m in meses:
            df = self._zip_mes(simbolo, f"velas {intervalo}", m,
                               f"data/futures/um/monthly/klines/{simbolo}/{intervalo}/{simbolo}-{intervalo}-{m}.zip")
            if df is not None:
                partes.append(_limpiar_csv_klines(df))
        if not partes:
            return pd.DataFrame()
        return a_dataframe(pd.concat(partes).values.tolist())

    def precio_marca_historico(self, simbolo: str, meses: list[str]) -> pd.DataFrame:
        """Velas de 1 h del precio de MARCA de Futuros USDⓈ-M desde los archivos mensuales oficiales (Arreglo 119).

        Binance liquida con el precio de marca, y con workingType=MARK_PRICE también dispara los stops con él."""
        partes = []
        for m in meses:
            df = self._zip_mes(simbolo, "marca 1h", m,
                               f"data/futures/um/monthly/markPriceKlines/{simbolo}/1h/{simbolo}-1h-{m}.zip")
            if df is not None:
                partes.append(_limpiar_csv_klines(df))
        if not partes:
            return pd.DataFrame()
        return a_dataframe(pd.concat(partes).values.tolist())

    def funding_historico(self, simbolo: str, meses: list[str]) -> pd.Series:
        """Tasas de funding desde los archivos mensuales oficiales: fracción por cobro, y cada cobro es de un periodo
        de 1, 2, 4 u 8 h (Binance cambia el intervalo sola; ver `intervalo_funding`)."""
        partes = []
        for m in meses:
            df = self._zip_mes(simbolo, "funding", m,
                               f"data/futures/um/monthly/fundingRate/{simbolo}/{simbolo}-fundingRate-{m}.zip")
            if df is None:
                continue
            if not str(df.iloc[0, 0]).isdigit():
                df = df.iloc[1:]
            # Arreglo 217: la columna 1 (funding_interval_hours) es el intervalo de cada cobro; se guarda aparte.
            iv = pd.to_numeric(df.iloc[:, 1], errors="coerce") if df.shape[1] > 2 else pd.Series(np.nan, index=df.index)
            partes.append(pd.concat([df.iloc[:, [0, 2]].astype(float), iv.rename("intervalo_h")], axis=1))
        if not partes:
            return pd.Series(dtype=float)
        x = pd.concat(partes)
        idx = pd.to_datetime(x.iloc[:, 0].astype("int64"), unit="ms", utc=True)
        iv = pd.Series(x["intervalo_h"].to_numpy(float), index=idx).sort_index()
        self.__dict__.setdefault("intervalos_funding_bajados", {})[simbolo] = iv[~iv.index.duplicated()]
        return pd.Series(x.iloc[:, 1].values, index=idx).sort_index().loc[lambda s: ~s.index.duplicated()]

    def funding_api(self, simbolo: str, inicio_ms: int) -> pd.Series:
        """Funding desde la API de Futuros."""
        filas = []
        cursor = inicio_ms
        while True:
            datos = self.futuros("/fapi/v1/fundingRate", {"symbol": simbolo, "startTime": cursor, "limit": 1000})
            if not datos:
                break
            filas.extend(datos)
            cursor = int(datos[-1]["fundingTime"]) + 1
            if len(datos) < 1000:
                break
        if not filas:
            return pd.Series(dtype=float)
        idx = pd.to_datetime([int(f["fundingTime"]) for f in filas], unit="ms", utc=True)
        return pd.Series([float(f["fundingRate"]) for f in filas], index=idx)


# ---------------------------------------------------------------------------
# Conversión y caché
# ---------------------------------------------------------------------------

def _a_ms(serie: pd.Series) -> pd.Series:
    """Algunos archivos nuevos de Binance usan microsegundos: los paso a milisegundos."""
    s = serie.astype("int64")
    return s.where(s < 10**14, s // 1000)


def _limpiar_csv_klines(df: pd.DataFrame) -> pd.DataFrame:
    if not str(df.iloc[0, 0]).isdigit():  # trae encabezado
        df = df.iloc[1:]
    df = df.iloc[:, :12].copy()
    df.columns = COLUMNAS
    return df


def a_dataframe(filas: list[list[Any]]) -> pd.DataFrame:
    """Convierte filas de klines en un DataFrame con índice de tiempo UTC (apertura de la vela)."""
    if not filas:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "quote_volume", "trades", "close_time"])
    df = pd.DataFrame([f[:12] for f in filas], columns=COLUMNAS)
    df["open_time"] = _a_ms(df["open_time"])
    df["close_time"] = _a_ms(df["close_time"])
    for c in ["open", "high", "low", "close", "volume", "quote_volume"]:
        df[c] = df[c].astype(float)
    df["trades"] = df["trades"].astype("int64")
    df.index = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    df.index.name = "tiempo"
    df["close_time"] = pd.to_datetime(df["close_time"], unit="ms", utc=True)
    df = df[["open", "high", "low", "close", "volume", "quote_volume", "trades", "close_time"]]
    return df[~df.index.duplicated(keep="last")].sort_index()


def guardar(df: pd.DataFrame, archivo: Path) -> None:
    archivo.parent.mkdir(parents=True, exist_ok=True)
    tmp = archivo.with_suffix(".tmp")
    df.drop(columns=["close_time"], errors="ignore").to_csv(tmp, compression="gzip")
    tmp.replace(archivo)


def leer(archivo: Path) -> pd.DataFrame:
    if not archivo.exists():
        return pd.DataFrame()
    df = pd.read_csv(archivo, index_col=0, compression="gzip")
    df.index = pd.to_datetime(df.index, utc=True)
    return df


def ruta_cache(cliente: ClienteBinance, mercado: str, intervalo: str, simbolo: str) -> Path:
    return cliente.cache / mercado.lower() / intervalo / f"{simbolo}.csv.gz"


def actualizar_spot(cliente: ClienteBinance, simbolo: str, intervalo: str, inicio: str,
                    fin: str | None = None) -> pd.DataFrame:
    """Descarga (o completa) el histórico de Spot de un símbolo y lo guarda en caché."""
    archivo = ruta_cache(cliente, "spot", intervalo, simbolo)
    viejo = leer(archivo)
    inicio_ms = int(pd.Timestamp(inicio, tz="UTC").value // 10**6)
    if not viejo.empty:
        inicio_ms = max(inicio_ms, int(viejo.index[-1].value // 10**6) + MS_POR_INTERVALO[intervalo])
    fin_ms = int(pd.Timestamp(fin, tz="UTC").value // 10**6) if fin else None
    nuevo = cliente.velas_api(simbolo, intervalo, inicio_ms, fin_ms)
    if nuevo.empty:
        return viejo
    nuevo = nuevo.drop(columns=["close_time"])
    df = pd.concat([viejo, nuevo]) if not viejo.empty else nuevo
    df = df[~df.index.duplicated(keep="last")].sort_index()
    guardar(df, archivo)
    return df


def meses_entre(inicio: str, fin: str) -> list[str]:
    """Lista de meses 'AAAA-MM' entre dos fechas (incluidas)."""
    p = pd.period_range(pd.Timestamp(inicio), pd.Timestamp(fin), freq="M")
    return [str(x) for x in p]


def ruta_manifiesto(archivo: Path) -> Path:
    """Arreglo 205: junto a cada caché de data.binance.vision, los meses que tiene (con su SHA256) y los que dieron 404."""
    return archivo.with_name(archivo.name.removesuffix(".csv.gz") + ".meses.json")


def _leer_manifiesto(archivo: Path, indice: pd.Index) -> dict[str, Any]:
    """El manifiesto de la caché; sin él (cachés de antes del 205), los meses usados salen del índice."""
    from .archivos import ArchivoDanado, leer_json_seguro
    man = ruta_manifiesto(archivo)
    if man.exists():
        try:
            d = leer_json_seguro(man)
            return {"usados": dict(d.get("usados") or {}), "sin_archivo": list(d.get("sin_archivo") or [])}
        except ArchivoDanado:
            pass
    meses = sorted({t.strftime("%Y-%m") for t in pd.DatetimeIndex(indice)}) if len(indice) else []
    return {"usados": {m: "" for m in meses}, "sin_archivo": []}


def _meses_que_faltan(man: dict[str, Any], pedidos: list[str]) -> list[str]:
    """Los meses pedidos que no están en la caché. Un 404 viejo no se repite: solo el del mes actual o el anterior
    (data.binance.vision publica cada mes a principios del siguiente). Un zip rechazado por checksum sí se repite."""
    hoy = pd.Timestamp(ahora_utc()).tz_localize(None).to_period("M")
    recientes = {str(hoy), str(hoy - 1)}
    viejos_404 = {m for m in man["sin_archivo"] if m not in recientes}
    return [m for m in pedidos if m not in man["usados"] and m not in viejos_404]


def _completar(cliente: ClienteBinance, simbolo: str, tipo: str, archivo: Path, viejo, pedidos: list[str], bajar,
               juntar) -> Any:
    """Arreglo 205: baja solo los meses que faltan (`bajar(meses)`), los junta con lo guardado (`juntar(viejo, nuevo)`
    → (datos, guardar)) y actualiza el manifiesto. Anota en `cliente.meses_usados[(símbolo, tipo)]` los meses de la
    caché."""
    from .archivos import escribir_json_seguro
    man = _leer_manifiesto(archivo, viejo.index)
    # Arreglo 213: solo cuentan como guardados los meses que tienen filas de verdad en la caché. Si se borraron los datos
    # (o parte) y quedó el manifiesto, esos meses se quitan y se vuelven a bajar (con su .CHECKSUM, como cualquier otro).
    presentes = {t.strftime("%Y-%m") for t in pd.DatetimeIndex(viejo.index)} if len(viejo.index) else set()
    perdidos = sorted(m for m in man["usados"] if m not in presentes)
    if perdidos:
        log.warning("%s no tiene los datos de %s que decía %s: se vuelven a bajar.", archivo.name, ", ".join(perdidos),
                    ruta_manifiesto(archivo).name)
        man["usados"] = {m: sha for m, sha in man["usados"].items() if m in presentes}
    faltan = _meses_que_faltan(man, pedidos)
    datos = viejo
    escribir = bool(perdidos)
    if faltan:
        antes = set(m for s, t, m in cliente.__dict__.get("meses_sin_archivo", []) if (s, t) == (simbolo, tipo))
        bajados = cliente.__dict__.setdefault("meses_bajados", {}).setdefault((simbolo, tipo), {})
        bajados_antes = dict(bajados)
        nuevo = bajar(faltan)
        nuevos_404 = [m for s, t, m in cliente.__dict__.get("meses_sin_archivo", [])
                      if (s, t) == (simbolo, tipo) and m in faltan and m not in antes]
        llegaron = {m: sha for m, sha in bajados.items() if m in faltan and m not in bajados_antes}
        if len(nuevo):
            datos = juntar(viejo, nuevo)
            man["usados"].update(llegaron)
        man["sin_archivo"] = sorted((set(man["sin_archivo"]) - set(llegaron)) | set(nuevos_404))
        escribir = escribir or bool(len(nuevo)) or bool(nuevos_404)
    if escribir:
        archivo.parent.mkdir(parents=True, exist_ok=True)
        escribir_json_seguro(ruta_manifiesto(archivo), {"usados": dict(sorted(man["usados"].items())),
                                                        "sin_archivo": man["sin_archivo"]})
    cliente.__dict__.setdefault("meses_usados", {})[(simbolo, tipo)] = sorted(man["usados"])
    return datos


def _juntar_velas(archivo: Path):
    def juntar(viejo: pd.DataFrame, nuevo: pd.DataFrame) -> pd.DataFrame:
        nuevo = nuevo.drop(columns=["close_time"], errors="ignore")
        df = pd.concat([viejo, nuevo]) if not viejo.empty else nuevo
        guardar(df[~df.index.duplicated(keep="last")].sort_index(), archivo)
        return leer(archivo)
    return juntar


def actualizar_futuros(cliente: ClienteBinance, simbolo: str, intervalo: str, inicio: str,
                       fin: str) -> tuple[pd.DataFrame, pd.Series]:
    """Velas y funding de Futuros desde los archivos mensuales oficiales, con caché. Arreglo 205: baja solo los meses que
    faltan hasta `fin` (los que ya están no se vuelven a bajar) y cada zip se verifica con su .CHECKSUM."""
    archivo = ruta_cache(cliente, "futuros", intervalo, simbolo)
    archivo_f = cliente.cache / "futuros" / "funding" / f"{simbolo}.csv.gz"
    pedidos = meses_entre(inicio, fin)
    velas = _completar(cliente, simbolo, f"velas {intervalo}", archivo, leer(archivo), pedidos,
                       lambda ms: cliente.velas_futuros_historicas(simbolo, intervalo, ms), _juntar_velas(archivo))
    funding = pd.Series(dtype=float)
    intervalos = pd.Series(dtype=float)        # Arreglo 217: funding_interval_hours de cada cobro (NaN = no se sabe)
    if archivo_f.exists():
        x = pd.read_csv(archivo_f, index_col=0, compression="gzip")
        x.index = pd.to_datetime(x.index, utc=True, format="ISO8601")
        funding = x.iloc[:, 0]
        if "intervalo_h" in x.columns:          # una caché de antes del 217 no la trae
            intervalos = pd.to_numeric(x["intervalo_h"], errors="coerce")

    def juntar_f(viejo: pd.Series, nuevo: pd.Series) -> pd.Series:
        nonlocal intervalos
        f = pd.concat([viejo, nuevo]) if not viejo.empty else nuevo
        f = f[~f.index.duplicated(keep="last")].sort_index()
        iv_nuevo = cliente.__dict__.get("intervalos_funding_bajados", {}).pop(simbolo, pd.Series(dtype=float))
        iv = pd.concat([intervalos, iv_nuevo]) if not intervalos.empty else iv_nuevo
        intervalos = iv[~iv.index.duplicated(keep="last")].reindex(f.index)
        archivo_f.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"funding": f, "intervalo_h": intervalos}).to_csv(archivo_f, compression="gzip")
        return f

    funding = _completar(cliente, simbolo, "funding", archivo_f, funding, pedidos,
                         lambda ms: cliente.funding_historico(simbolo, ms), juntar_f)
    iv = intervalos.reindex(funding.index) if not intervalos.empty else pd.Series(np.nan, index=funding.index)
    cliente.__dict__.setdefault("intervalos_funding", {})[simbolo] = iv
    return velas, funding


INTERVALOS_FUNDING_H = (1, 2, 4, 8)


def intervalo_funding(serie: pd.Series) -> pd.Series:
    """Horas de cada cobro de funding: desde el cobro anterior, redondeadas a 1, 2, 4 u 8 (Arreglo 118).

    Binance cobra cada 8, 4, 2 o 1 h y lo cambia sola (si un cobro toca el tope, la moneda pasa a cada hora y no
    regresa sola; vigente desde 2025-05-02). El primer cobro toma el intervalo del siguiente; con un solo cobro, 8 h.
    Un hueco de datos de más de 8 h cuenta como 8. Solo informa: la señal de E5 no lo usa."""
    if serie.empty:
        return pd.Series(dtype="int64", index=serie.index)
    s = serie.sort_index()
    horas = (s.index.floor("s").to_series().diff().dt.total_seconds() / 3600.0).to_numpy()
    opciones = np.array(INTERVALOS_FUNDING_H, dtype=float)
    iv = np.full(len(s), 8, dtype="int64")
    for k in range(1, len(s)):
        iv[k] = int(opciones[np.argmin(np.abs(opciones - min(horas[k], 8.0)))])
    if len(s) > 1:
        iv[0] = iv[1]
    return pd.Series(iv, index=s.index).reindex(serie.index)


def funding_por_8h(serie: pd.Series) -> pd.Series:
    """La tasa de cada cobro llevada a 8 h: tasa × 8 ÷ horas del cobro (Arreglo 118). Solo informa."""
    return serie * 8.0 / intervalo_funding(serie).astype(float)


def ruta_marca(cliente: ClienteBinance, simbolo: str) -> Path:
    """Caché de las velas de 1 h del precio de marca de Futuros."""
    return ruta_cache(cliente, "futuros", "marca_1h", simbolo)


def actualizar_precio_marca(cliente: ClienteBinance, simbolo: str, inicio: str, fin: str) -> pd.DataFrame:
    """Velas de 1 h del precio de marca, con caché, igual que las velas de Futuros: los meses guardados no se vuelven a
    bajar; los que faltan hasta `fin` sí (Arreglo 205). Solo datos (Arreglo 119)."""
    archivo = ruta_marca(cliente, simbolo)
    return _completar(cliente, simbolo, "marca 1h", archivo, leer(archivo), meses_entre(inicio, fin),
                      lambda ms: cliente.precio_marca_historico(simbolo, ms), _juntar_velas(archivo))


def resamplear(df: pd.DataFrame, regla: str = "4h") -> pd.DataFrame:
    """Convierte velas de 1 h en velas de 4 h (o 1 d), alineadas a medianoche UTC como Binance.

    Una vela de 4 h solo se arma si están sus 4 velas de 1 h (si falta alguna, se descarta).
    """
    if df.empty:
        return df
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum",
           "quote_volume": "sum", "trades": "sum"}
    cols = {k: v for k, v in agg.items() if k in df.columns}
    g = df.resample(regla, label="left", closed="left")
    out = g.agg(cols)
    cuenta = g["close"].count()
    esperado = int(pd.Timedelta(regla) / pd.Timedelta("1h"))
    out = out[cuenta >= esperado]
    return out.dropna(subset=["close"])


def descargar_muchos(funcion, argumentos: list[tuple], hilos: int = 8) -> list[Any]:
    """Corre descargas en paralelo (las peticiones son ligeras y Binance permite muchas por minuto)."""
    resultados = []
    with ThreadPoolExecutor(max_workers=hilos) as ex:
        futuros = [ex.submit(funcion, *a) for a in argumentos]
        for f in futuros:
            try:
                resultados.append(f.result())
            except Exception as e:  # noqa: BLE001 - se registra y se sigue con los demás
                log.warning("Falló una descarga: %s", e)
                resultados.append(None)
    return resultados


def ahora_utc() -> datetime:
    return datetime.now(timezone.utc)
