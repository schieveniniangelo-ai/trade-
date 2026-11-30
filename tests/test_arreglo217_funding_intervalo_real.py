"""Arreglo 217: los cobros de funding que faltan se cuentan con el intervalo que dice Binance (SOLO AVISOS).

Antes `huecos_funding` adivinaba el intervalo por las separaciones (Arreglo 207): en una serie de cada 4 h a la que le
faltan cobros alternos, las separaciones de 8 h seguidas parecían un tramo de 8 h y el aviso decía «0 faltantes».
Ahora:
* la descarga histórica guarda la columna funding_interval_hours de los zips (también en la caché) y validar-futuros
  la usa para contar;
* el papel (`cargar`) pide /fapi/v1/fundingInfo una vez: las monedas que no aparecen cobran cada 8 h; si no contesta,
  se cuenta como el 207 y no se apaga nada;
* lo que no se sabe (cachés de antes del 217) sigue con los tramos del 207.
Solo avisos: `freno_huecos` (210) y `entradas_ok` no cambian. Sin red.
"""
from __future__ import annotations

import hashlib
import io
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from apoyo_futuros import MS, ClienteFalso, Respuesta
from sobreviviente import datos as D
from sobreviviente import reglamento as RGL
from sobreviviente.futuros import config
from sobreviviente.futuros import datos_publicos as DP
from sobreviviente.futuros import validar as VF

AHORA = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
INICIO = pd.Timestamp("2026-11-01", tz="UTC")
H = 3_600_000


def _cada_4h_sin_alternos() -> tuple[pd.Series, pd.DatetimeIndex]:
    """Cada 4 h durante 2 días (12 cobros) menos 4 alternos (posiciones 3, 5, 7 y 9)."""
    todos = pd.date_range(INICIO, periods=12, freq="4h")
    quitar = [3, 5, 7, 9]
    return pd.Series(0.0001, index=todos.delete(quitar)), todos[quitar]


# ---------------------------------------------------------------------------- la cuenta
def test_cada_4h_con_4_cobros_alternos_faltantes_dice_4():
    s, faltan = _cada_4h_sin_alternos()
    assert DP.huecos_funding(s)["faltan"] == 0                    # el 207 creía ver un tramo de 8 h
    h = DP.huecos_funding(s, 4)
    assert h["faltan"] == 4 and h["recibidos"] == 8 and h["esperados"] == 12
    assert h["desde"] == faltan[0] and h["hasta"] == faltan[-1]
    assert h["intervalo_h"] == 4 and h["tramos"] == [{"desde": INICIO, "intervalo_h": 4}]
    aviso = DP.texto_huecos("DOGEUSDT", {"funding": h})
    assert aviso and "faltan 4 cobros de funding (cada 4 h)" in aviso[0] and "solo aviso" in aviso[0]


def test_con_la_serie_de_intervalos_por_cobro_tambien_dice_4():
    s, _ = _cada_4h_sin_alternos()
    iv = pd.Series(4, index=s.index)
    assert DP.huecos_funding(s, iv)["faltan"] == 4


def test_lo_que_no_se_sabe_sigue_con_el_207():
    s, _ = _cada_4h_sin_alternos()
    sin = DP.huecos_funding(s)
    assert DP.huecos_funding(s, None) == sin
    assert DP.huecos_funding(s, pd.Series(float("nan"), index=s.index)) == sin
    assert DP.huecos_funding(s, 3) == sin                         # 3 h no es un intervalo de Binance: no se usa
    assert DP.huecos_funding(s, "raro") == sin


def test_intervalo_que_cambia_dentro_de_la_ventana_con_la_columna_de_los_zips():
    a = pd.date_range(INICIO, periods=6, freq="8h")
    b = pd.date_range(a[-1] + pd.Timedelta(hours=4), periods=6, freq="4h")
    s = pd.Series(0.0001, index=a.append(b))
    iv = pd.Series([8] * 6 + [4] * 6, index=s.index)
    h = DP.huecos_funding(s, iv)
    assert h["faltan"] == 0 and h["intervalo_h"] == 4
    assert [t["intervalo_h"] for t in h["tramos"]] == [8, 4]
    h = DP.huecos_funding(s.drop(b[2]), iv.drop(b[2]))
    assert h["faltan"] == 1 and h["desde"] == b[2]


def test_mitad_conocida_y_mitad_no():
    s, _ = _cada_4h_sin_alternos()
    iv = pd.Series(float("nan"), index=s.index)
    iv.iloc[4:] = 4                                               # solo la segunda mitad trae el intervalo
    assert DP.huecos_funding(s, iv)["faltan"] >= 2


# ---------------------------------------------------------------------------- los zips y la caché
def _zip(lineas: list[str]) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("x.csv", "\n".join(lineas) + "\n")
    return b.getvalue()


def _cliente_zips(tmp_path, meses: list[str], paso_h: int = 4, quitar_cada: int = 0):
    """data.binance.vision falso con funding cada `paso_h` h (columna funding_interval_hours) y velas de 4 h."""
    archivos = {}
    for m in meses:
        ini = pd.Timestamp(m + "-01", tz="UTC")
        a, b = int(ini.value // 10**6), int((ini + pd.offsets.MonthBegin(1)).value // 10**6)
        ts = list(range(a, b, paso_h * H))
        if quitar_cada:
            ts = [t for k, t in enumerate(ts) if not (k % quitar_cada == 1 and 0 < k < len(ts) - 1)]
        fund = _zip(["calc_time,funding_interval_hours,last_funding_rate"] + [f"{t},{paso_h},0.0001" for t in ts])
        velas = _zip([f"{t},1,2,0.5,1.5,10,{t + 4 * H - 1},15,3,0,0,0" for t in range(a, b, 4 * H)])
        for ruta, cont in ((f"data/futures/um/monthly/fundingRate/BTCUSDT/BTCUSDT-fundingRate-{m}.zip", fund),
                           (f"data/futures/um/monthly/klines/BTCUSDT/4h/BTCUSDT-4h-{m}.zip", velas)):
            archivos[ruta] = cont
            archivos[ruta + ".CHECKSUM"] = f"{hashlib.sha256(cont).hexdigest()}  x\n".encode()
    c = object.__new__(D.ClienteBinance)
    c.url_hist = "https://falso"
    c.cache = tmp_path / "cache"

    def _get(url, params=None):
        ruta = url.removeprefix("https://falso/")
        if ruta in archivos:
            return SimpleNamespace(status_code=200, content=archivos[ruta], text="")
        return SimpleNamespace(status_code=404, content=b"", text="")
    c._get = _get
    return c


def test_la_descarga_guarda_el_intervalo_de_los_zips_y_lo_deja_en_la_cache(tmp_path):
    c = _cliente_zips(tmp_path, ["2024-01"], paso_h=4, quitar_cada=2)
    _, f = D.actualizar_futuros(c, "BTCUSDT", "4h", "2024-01-01", "2024-01-31")
    iv = c.intervalos_funding["BTCUSDT"]
    assert len(iv) == len(f) and set(iv.dropna()) == {4.0} and iv.index.equals(f.index)
    x = pd.read_csv(c.cache / "futuros" / "funding" / "BTCUSDT.csv.gz", index_col=0, compression="gzip")
    assert list(x.columns) == ["funding", "intervalo_h"] and set(x["intervalo_h"]) == {4.0}
    esperado = 31 * 6 // 2 - 1                                    # cobros alternos quitados, menos el primero/último
    assert DP.huecos_funding(f, iv)["faltan"] == esperado
    assert DP.huecos_funding(f)["faltan"] == 0                    # adivinando no se veían
    c2 = _cliente_zips(tmp_path, [], paso_h=4)                     # segunda corrida: todo sale de la caché
    _, f2 = D.actualizar_futuros(c2, "BTCUSDT", "4h", "2024-01-01", "2024-01-31")
    assert set(c2.intervalos_funding["BTCUSDT"].dropna()) == {4.0} and len(f2) == len(f)


def test_cache_de_antes_del_217_sin_columna_sigue_como_el_207(tmp_path):
    c = _cliente_zips(tmp_path, ["2024-01"], paso_h=8)
    D.actualizar_futuros(c, "BTCUSDT", "4h", "2024-01-01", "2024-01-31")
    arch = c.cache / "futuros" / "funding" / "BTCUSDT.csv.gz"
    x = pd.read_csv(arch, index_col=0, compression="gzip")
    x["funding"].to_csv(arch, compression="gzip")                  # como se guardaba antes: una sola columna
    c2 = _cliente_zips(tmp_path, [], paso_h=8)
    _, f = D.actualizar_futuros(c2, "BTCUSDT", "4h", "2024-01-01", "2024-01-31")
    iv = c2.intervalos_funding["BTCUSDT"]
    assert len(f) == 31 * 3 and iv.isna().all()
    assert DP.huecos_funding(f, iv) == DP.huecos_funding(f)


def test_validar_pasa_los_intervalos_de_la_descarga():
    s, _ = _cada_4h_sin_alternos()
    cli = SimpleNamespace(intervalos_funding={"DOGEUSDT": pd.Series(4, index=s.index)})
    v = pd.DataFrame(index=pd.DatetimeIndex([], tz="UTC"))
    h = VF._huecos_moneda("DOGEUSDT", v, pd.DataFrame(), s, cli, "2026-11-01", "2026-11-30")
    assert h["funding"]["faltan"] == 4
    h = VF._huecos_moneda("DOGEUSDT", v, pd.DataFrame(), s, SimpleNamespace(), "2026-11-01", "2026-11-30")
    assert h["funding"]["faltan"] == 0                             # sin intervalos: como el 207


# ---------------------------------------------------------------------------- el papel (fundingInfo)
@pytest.fixture
def reg(tmp_path):
    return RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos")})


class SinAlternos(ClienteFalso):
    """ClienteFalso cuyo DOGEUSDT (cada 4 h según fundingInfo) pierde cobros alternos; `info` cambia fundingInfo."""

    def __init__(self, reg, info=None, **kw):
        super().__init__(reg, fin=AHORA, **kw)
        self.info = info

    def _get(self, url, params=None, intentos=3):
        if url.endswith("/fapi/v1/fundingInfo") and self.info is not None:
            self.urls.append(url)
            return self.info
        r = super()._get(url, params, intentos)
        if url.endswith("/fapi/v1/fundingRate") and (params or {}).get("symbol") == "DOGEUSDT":
            filas = r._cuerpo
            r = Respuesta(200, [x for k, x in enumerate(filas) if not (k % 2 == 1 and 0 < k < len(filas) - 1)])
        return r


def test_cargar_usa_fundingInfo_y_avisa_los_alternos(reg):
    cfg = config.leer(reg)
    d = DP.cargar(SinAlternos(reg), cfg, AHORA)
    f = d.huecos["DOGEUSDT"]["funding"]
    assert f["intervalo_h"] == 4 and f["faltan"] > 0
    assert any("DOGEUSDT" in a and "cobros de funding (cada 4 h)" in a for a in d.avisos)
    assert all(d.huecos[s]["funding"]["faltan"] == 0 for s in cfg["monedas"] if s != "DOGEUSDT")
    assert d.entradas_ok                                           # solo avisa


def test_ayudante_alineado_sin_huecos_no_avisa_funding(reg):
    cfg = config.leer(reg)
    d = DP.cargar(ClienteFalso(reg, fin=AHORA), cfg, AHORA)
    assert d.huecos["DOGEUSDT"]["funding"]["intervalo_h"] == 4
    assert all(d.huecos[s]["funding"]["faltan"] == 0 for s in cfg["monedas"])
    assert not any("funding" in a for a in d.avisos)


@pytest.mark.parametrize("respuesta", [Respuesta(500, {"msg": "error"}), Respuesta(200, {"no": "es lista"}),
                                       Respuesta(200, [{"sin": "symbol"}])])
def test_fundingInfo_que_falla_no_apaga_nada_y_cuenta_como_el_207(reg, respuesta):
    cfg = config.leer(reg)
    cli = SinAlternos(reg, info=respuesta)
    d = DP.cargar(cli, cfg, AHORA)
    assert d.entradas_ok and d.disponible
    assert d.huecos["DOGEUSDT"]["funding"]["faltan"] == 0           # el 207 no ve los alternos
    assert any(u.endswith("/fapi/v1/fundingInfo") for u in cli.urls)


def test_moneda_que_fundingInfo_no_lista_cobra_cada_8(reg):
    cli = SinAlternos(reg, info=Respuesta(200, []))
    assert DP.intervalos_funding_api(cli, ["SOLUSDT", "DOGEUSDT"]) == {"SOLUSDT": 8, "DOGEUSDT": 8}
    assert DP.intervalos_funding_api(ClienteFalso(reg, fin=AHORA), ["SOLUSDT", "DOGEUSDT"]) == \
        {"SOLUSDT": 8, "DOGEUSDT": 4}


def test_el_freno_del_210_no_cambia(reg, monkeypatch):
    cfg = config.leer(reg)
    d = DP.cargar(SinAlternos(reg), cfg, AHORA)
    con = DP.freno_huecos(d, cfg, reg)
    monkeypatch.setattr(DP, "intervalos_funding_api", lambda *a: None)
    d2 = DP.cargar(SinAlternos(reg), cfg, AHORA)
    assert DP.freno_huecos(d2, cfg, reg) == con
    assert d.entradas_ok == d2.entradas_ok
