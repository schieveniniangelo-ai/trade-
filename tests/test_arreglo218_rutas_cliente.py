"""Arreglo 218: la lista blanca de Futuros se revisa dentro de `ClienteBinance.futuros`, con la URL final.

Antes (208) solo `futuros/datos_publicos.py` pasaba por `_pedir`: validar-futuros, backtest, futuros-capital, `verificar`
(__main__) y ESTELA llamaban a `ClienteBinance.futuros` sin revisión. Ahora el cliente arma la URL final
(`url_futuros + ruta`) y, si no es un GET público de la lista (RUTAS_F1 con /fapi/v1/ping y las 5 rutas de
RUTAS_ESTELA en fapi.binance.com), lanza RutaNoPermitida ANTES de pedir nada. /fapi/v1/time no se usa: no se agrega.
validar-futuros y futuros-capital ya no convierten ese error en un aviso. ESTELA sigue funcionando. Sin red, sin llaves.
"""
from __future__ import annotations

import ast
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from apoyo_futuros import ClienteFalso, Respuesta
from sobreviviente import archivos as AR
from sobreviviente import backtest as B
from sobreviviente import datos as D
from sobreviviente import estela as ES
from sobreviviente import estela_vivo as EV
from sobreviviente import futuros_capital as FCAP
from sobreviviente import reglamento as RGL
from sobreviviente.futuros import config
from sobreviviente.futuros import datos_publicos as DP
from sobreviviente.futuros import validar as VF

RAIZ = Path(__file__).resolve().parent.parent
ORDEN = "/fapi/v1/" + "order"                     # partido, como en el 208
AHORA = datetime(2026, 11, 11, 0, 20, tzinfo=timezone.utc)


@pytest.fixture
def reg(tmp_path):
    r = RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos")})
    r.ruta = tmp_path / "reglamento.yaml"
    return r


class Espia(D.ClienteBinance):
    """El cliente real; solo `_get` (el único punto con HTTP) anota la URL y contesta lo de `respuestas`."""

    def __init__(self, reg, respuestas=None):
        super().__init__(reg)
        self.visitas: list[str] = []
        self.respuestas = respuestas or {}

    def _get(self, url, params=None, intentos=3):
        self.visitas.append(url)
        ruta = url.removeprefix(self.url_futuros)
        r = self.respuestas.get(ruta, [])
        return r(params) if callable(r) else Respuesta(200, r)


# ---------------------------------------------------------------------------- la revisión, antes de pedir
@pytest.mark.parametrize("ruta", [ORDEN, "/fapi/v2/account", "/fapi/v1/" + "leverage", "/fapi/v1/listenKey",
                                  "/fapi/v1/time", "/fapi/v1/klines/../" + "order", "/futures/data/otraCosa",
                                  "/sapi/v1/capital/config/getall", "/api/v3/klines", ""])
def test_una_ruta_fuera_de_la_lista_truena_antes_de_pedir_nada(reg, ruta):
    cli = Espia(reg)
    with pytest.raises(D.RutaNoPermitida, match="no está en la lista blanca de Futuros.*no se llamó a la red"):
        cli.futuros(ruta, {"symbol": "BTCUSDT"})
    assert cli.visitas == []


@pytest.mark.parametrize("base", ["https://otro.ejemplo.com", "http://fapi.binance.com", "https://fapi.binance.com.mal.com",
                                  "https://fapi.binance.com@mal.com"])
def test_la_url_final_cuenta_un_host_cambiado_truena(reg, base):
    cli = Espia(reg)
    cli.url_futuros = base
    with pytest.raises(D.RutaNoPermitida):
        cli.futuros("/fapi/v1/klines")
    assert cli.visitas == []


def test_truena_aunque_futuros_ya_este_marcado_como_bloqueado(reg):
    cli = Espia(reg)
    cli.futuros_disponible = False
    with pytest.raises(D.RutaNoPermitida):
        cli.futuros(ORDEN)
    with pytest.raises(D.ErrorDatos, match="no está disponible"):
        cli.futuros("/fapi/v1/ping")                               # una ruta buena sigue como antes
    assert cli.visitas == []


def test_las_rutas_de_la_lista_si_salen(reg):
    for ruta in D.RUTAS_F1 + D.RUTAS_ESTELA:
        cli = Espia(reg)
        assert cli.futuros(ruta) == []
        assert cli.visitas == ["https://fapi.binance.com" + ruta]


def test_la_lista():
    assert "/fapi/v1/ping" in D.RUTAS_F1 and "/fapi/v1/time" not in D.RUTAS_F1 + D.RUTAS_ESTELA
    assert DP.RUTAS_PERMITIDAS is D.RUTAS_F1 and DP.RutaNoPermitida is D.RutaNoPermitida
    assert not issubclass(D.RutaNoPermitida, D.ErrorDatos)
    for r in D.RUTAS_F1 + D.RUTAS_ESTELA:
        assert not any(x in r.lower() for x in ("/order", "/account", "/listenkey", "/leverage", "/margin",
                                                "positionrisk", "/balance", "/usertrades", "/income", "/batch"))
    assert all(r.startswith("/fapi/v1/") for r in D.RUTAS_F1)


def _rutas_estela_en_el_codigo() -> set[str]:
    usadas = {"/futures/data/" + ruta for ruta, _ in ES.API_EQUIVALENTE.values()}
    for nodo in ast.walk(ast.parse((RAIZ / "sobreviviente" / "estela_vivo.py").read_text(encoding="utf-8"))):
        if isinstance(nodo, ast.Constant) and isinstance(nodo.value, str) and nodo.value.startswith("/futures/data/"):
            usadas.add(nodo.value)
    return usadas


def test_rutas_estela_son_solo_las_5_que_estela_ya_usa():
    assert len(D.RUTAS_ESTELA) == 5 and set(D.RUTAS_ESTELA) == _rutas_estela_en_el_codigo()


# ---------------------------------------------------------------------------- todos piden por ahí
def _sin(monkeypatch, ruta):
    monkeypatch.setattr(D, "RUTAS_F1", tuple(r for r in D.RUTAS_F1 if r != ruta))


def test_exchange_info_velas_y_funding_de_futuros_pasan_por_la_revision(reg, monkeypatch):
    cli = Espia(reg)
    for ruta, llamar in [("/fapi/v1/exchangeInfo", lambda: cli.exchange_info("FUTUROS", forzar=True)),
                         ("/fapi/v1/klines", lambda: cli.velas_api("SOLUSDT", "4h", 0, 10**12, mercado="FUTUROS")),
                         ("/fapi/v1/fundingRate", lambda: cli.funding_api("SOLUSDT", 0))]:
        _sin(monkeypatch, ruta)
        with pytest.raises(D.RutaNoPermitida, match=ruta):
            llamar()
        assert cli.visitas == []
        monkeypatch.undo()


def test_verificar_pide_ping_por_ahi(tmp_path, monkeypatch, capsys):
    from sobreviviente import __main__ as MAIN
    ruta = tmp_path / "reglamento.yaml"                     # copia: nada se escribe en el repositorio
    ruta.write_text((RAIZ / "reglamento.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    vistos = []
    monkeypatch.setattr(D.ClienteBinance, "_get", lambda self, url, params=None, intentos=3:
                        (vistos.append(url), Respuesta(200, {}))[1])
    _sin(monkeypatch, "/fapi/v1/ping")
    assert MAIN.main(["--reglamento", str(ruta), "verificar"]) != 0
    salida = capsys.readouterr().out
    assert "RutaNoPermitida" in salida and "fapi.binance.com/fapi/v1/ping no está en la lista blanca" in salida
    assert not any("fapi" in u for u in vistos)                  # el ping nunca salió
    monkeypatch.undo()
    monkeypatch.setattr(D.ClienteBinance, "_get", lambda self, url, params=None, intentos=3:
                        (vistos.append(url), Respuesta(200, {}))[1])
    MAIN.main(["--reglamento", str(ruta), "verificar"])
    assert "✅ Conexión a datos de Futuros" in capsys.readouterr().out    # con la lista normal, ping sí sale
    assert "https://fapi.binance.com/fapi/v1/ping" in vistos


def test_backtest_y_futuros_capital_no_esconden_el_error(reg, monkeypatch):
    _sin(monkeypatch, "/fapi/v1/exchangeInfo")
    with pytest.raises(D.RutaNoPermitida):
        B.filtros_futuros(Espia(reg), ["BTCUSDT"])
    monkeypatch.setattr(FCAP.D, "ClienteBinance", lambda r: Espia(r))
    with pytest.raises(D.RutaNoPermitida):
        FCAP.comando(reg, type("A", (), {"simbolos": None})(), avisar=lambda *a: None)


def test_validar_futuros_no_lo_convierte_en_aviso(reg, monkeypatch):
    cfg = config.leer(reg)
    vacio = (pd.DataFrame(), pd.Series(dtype=float))
    monkeypatch.setattr(VF.D, "actualizar_futuros", lambda *a, **k: vacio)
    monkeypatch.setattr(VF.D, "actualizar_precio_marca", lambda *a, **k: pd.DataFrame())
    _sin(monkeypatch, "/fapi/v1/exchangeInfo")
    with pytest.raises(D.RutaNoPermitida):
        VF.cargar_mercado(reg, Espia(reg), cfg, "2024-01-01", "2024-01-31")
    monkeypatch.undo()
    monkeypatch.setattr(VF.D, "actualizar_futuros", lambda *a, **k: vacio)
    monkeypatch.setattr(VF.D, "actualizar_precio_marca", lambda *a, **k: pd.DataFrame())
    cli = Espia(reg, {"/fapi/v1/exchangeInfo": lambda p: Respuesta(451, {})})
    m = VF.cargar_mercado(reg, cli, cfg, "2024-01-01", "2024-01-31")    # bloqueado por región: aviso, como antes
    assert any("exchangeInfo de Futuros no disponible" in a for a in m.avisos)


def test_futuros_papel_sigue_igual_con_el_cliente_falso(reg):
    cli = ClienteFalso(reg)
    d = DP.cargar(cli, config.leer(reg))
    assert d.disponible and d.velas and cli.urls and all(D.ruta_futuros_permitida(u) for u in cli.urls
                                                         if "fapi" in u)


# ---------------------------------------------------------------------------- ESTELA sigue funcionando
def _respuestas_estela():
    fila = {"longShortRatio": "1.5", "buySellRatio": "1.1", "sumOpenInterest": "100", "timestamp": 0}
    info = {"symbols": [{"symbol": s, "contractType": "PERPETUAL", "status": "TRADING"}
                        for s in ("BTCUSDT", "ETHUSDT", "SOLUSDT")]}

    def datos(p):
        t = int(p.get("endTime", 0)) - 299_999 if "endTime" in p else 0
        return Respuesta(200, [{**fila, "timestamp": t}])
    return {"/fapi/v1/exchangeInfo": info, **{r: datos for r in D.RUTAS_ESTELA}}


def test_estela_guarda_su_foto_por_el_cliente_real(reg):
    cli = Espia(reg, _respuestas_estela())
    ok, msg = EV.guardar_foto(reg, cli, ahora=AHORA)
    assert ok, msg
    assert "Foto de ESTELA del 2026-11-10 guardada" in msg
    foto = AR.leer_json_seguro(next((Path(reg.get("datos.carpeta")) / "estela").glob("*.json")))
    assert sorted(foto["simbolos"]) == ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    rutas = {u.removeprefix("https://fapi.binance.com") for u in cli.visitas}
    assert rutas == {"/fapi/v1/exchangeInfo", "/futures/data/topLongShortPositionRatio",
                     "/futures/data/globalLongShortAccountRatio"}


def test_estela_verificar_columnas_pide_sus_5_rutas_por_el_cliente_real(reg, monkeypatch):
    cli = Espia(reg, _respuestas_estela())
    pedidas = []
    real = D.ClienteBinance.futuros

    def futuros(self, ruta, params=None):
        pedidas.append(ruta)
        return real(self, ruta, params)
    monkeypatch.setattr(D.ClienteBinance, "futuros", futuros)
    monkeypatch.setattr(cli, "_get", lambda url, params=None, intentos=3: (
        Respuesta(404, {}) if "data.binance.vision" in url else Espia._get(cli, url, params)))
    out = ES.verificar_columnas_api(cli)
    assert out == {"ok": False, "motivo": out["motivo"]} and "no hay archivo" in out["motivo"]   # sin zip: no pide API
    zip_ok = type("R", (), {"status_code": 200, "content": b""})()
    import io
    import zipfile
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("m.csv", "create_time," + ",".join(ES.API_EQUIVALENTE) + "\n2026-11-01 00:00:00,1.5,1.5,1.5,1.1,100\n")
    zip_ok.content = b.getvalue()
    monkeypatch.setattr(cli, "_get", lambda url, params=None, intentos=3: (
        zip_ok if "data.binance.vision" in url else Espia._get(cli, url, params)))
    out = ES.verificar_columnas_api(cli)
    assert "motivo" not in out and set(out["columnas"]) == set(ES.API_EQUIVALENTE)
    assert set(pedidas) == set(D.RUTAS_ESTELA)
