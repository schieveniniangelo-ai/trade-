"""Arreglo 219: `futuros-papel --reiniciar` más claro.

* Si el bloque futuros_papel del reglamento tiene problemas (CF.leer lanza ErrorConfigFuturos), el reinicio ya no
  truena: dice un mensaje sencillo, como `comando`, regresa 1 y no mueve nada.
* Antes de archivar (y también sin --si, en la explicación) dice cuántas posiciones de papel abiertas tiene F y cuáles.
  Si F.json no se puede leer lo dice y archiva igual (para eso es el reinicio). Sin red.
"""
from __future__ import annotations

import hashlib
import json
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sobreviviente import reglamento as RGL
from sobreviviente.futuros import cli as FC
from sobreviviente.futuros import config as CF

RAIZ = Path(__file__).resolve().parent.parent
AHORA = datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc)
DOS = [{"simbolo": "SOLUSDT", "lado": "LARGO", "entrada": 150.0, "cantidad": 0.1},
       {"simbolo": "XRPUSDT", "lado": "CORTO", "entrada": 2.0, "cantidad": 5.0}]


@pytest.fixture
def r(tmp_path):
    reg = RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos")})
    reg.ruta = tmp_path / "reglamento.yaml"
    return reg


def _f(tmp_path, contenido) -> Path:
    fut = tmp_path / "datos" / "papel_futuros"
    fut.mkdir(parents=True, exist_ok=True)
    (fut / "F.json").write_text(contenido if isinstance(contenido, str) else json.dumps(contenido), encoding="utf-8")
    return fut


def _huella(raiz: Path) -> dict[str, str]:
    return {str(p.relative_to(raiz)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(raiz.rglob("*")) if p.is_file()}


# ---------------------------------------------------------------------------- configuración con problemas
def test_configuracion_mala_da_mensaje_sencillo_y_no_mueve_nada(tmp_path, capsys):
    reg = RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos"), "futuros_papel.apalancamiento_tope": 5})
    fut = _f(tmp_path, {"cartera": "F", "posiciones": DOS})
    antes = _huella(tmp_path)
    for si in (False, True):
        assert FC.reiniciar(reg, si=si, ahora=AHORA) == 1
        out = capsys.readouterr().out
        assert out.splitlines()[0] == FC.ENCABEZADO
        assert "❌ No puedo reiniciar el papel de Futuros: el bloque futuros_papel de reglamento.yaml tiene problemas. " \
               "No moví nada." in out
        assert "apalancamiento_tope = 5" in out and "Traceback" not in out
    assert _huella(tmp_path) == antes and (fut / "F.json").exists()


def test_bloque_que_no_es_diccionario_tambien(tmp_path, capsys):
    reg = RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos"), "futuros_papel": "raro"})
    assert FC.reiniciar(reg, si=True, ahora=AHORA) == 1
    assert "futuros_papel debe ser un bloque" in capsys.readouterr().out


def test_por_comando_con_reiniciar(tmp_path, capsys):
    reg = RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos"), "futuros_papel.monedas": ["PEPEUSDT"]})
    fut = _f(tmp_path, {"cartera": "F", "posiciones": DOS})
    assert FC.comando(reg, Namespace(reiniciar=True, si=True)) == 1
    out = capsys.readouterr().out
    assert "No moví nada" in out and "PEPEUSDT" in out and "Traceback" not in out
    assert sorted(p.name for p in fut.iterdir()) == ["F.json"]


# ---------------------------------------------------------------------------- posiciones abiertas
def test_dice_las_posiciones_abiertas_antes_de_archivar(r, tmp_path, capsys):
    fut = _f(tmp_path, {"cartera": "F", "capital": 40.0, "posiciones": DOS})
    assert FC.reiniciar(r, si=True, ahora=AHORA) == 0
    out = capsys.readouterr().out
    aviso = "⚠️ F tiene 2 posiciones de papel abiertas (SOLUSDT LARGO, XRPUSDT CORTO): se archivan con todo lo demás"
    assert aviso in out and "👍 Papel de Futuros reiniciado" in out
    assert out.index(aviso) < out.index("👍")                      # antes de archivar
    assert (fut / "archivo_2026-11-30_180000Z" / "F.json").exists() and not (fut / "F.json").exists()


def test_sin_si_tambien_lo_dice_y_no_mueve_nada(r, tmp_path, capsys):
    _f(tmp_path, {"cartera": "F", "posiciones": DOS[:1]})
    antes = _huella(tmp_path)
    assert FC.reiniciar(r) == 0
    out = capsys.readouterr().out
    assert "⚠️ F tiene 1 posición de papel abierta (SOLUSDT LARGO): se archiva con todo lo demás" in out
    assert "No hice nada" in out and _huella(tmp_path) == antes


def test_sin_posiciones_y_sin_f_json(r, tmp_path, capsys):
    _f(tmp_path, {"cartera": "F", "posiciones": []})
    assert FC.reiniciar(r, si=True, ahora=AHORA) == 0
    assert "F tiene 0 posiciones de papel abiertas." in capsys.readouterr().out
    assert FC.reiniciar(r) == 0
    assert "F no tiene posiciones de papel abiertas (no hay datos/papel_futuros/F.json)." in capsys.readouterr().out


@pytest.mark.parametrize("contenido,frase", [("{roto", "No pude leer F.json para contar sus posiciones abiertas"),
                                             ('{"posiciones": "x"}', "F.json no trae una lista de posiciones"),
                                             ("[1, 2]", "F.json no trae una lista de posiciones")])
def test_f_json_que_no_se_lee_se_dice_y_se_archiva_igual(r, tmp_path, capsys, contenido, frase):
    fut = _f(tmp_path, contenido)
    assert FC.reiniciar(r, si=True, ahora=AHORA) == 0
    out = capsys.readouterr().out
    assert frase in out and "👍 Papel de Futuros reiniciado" in out
    assert (fut / "archivo_2026-11-30_180000Z" / "F.json").read_text(encoding="utf-8") == contenido


def test_comando_sigue_igual_con_configuracion_mala(tmp_path, capsys, monkeypatch):
    reg = RGL.cargar().copia_con({"datos.carpeta": str(tmp_path / "datos")})
    monkeypatch.setattr(CF, "leer", lambda *a, **k: (_ for _ in ()).throw(CF.ErrorConfigFuturos(["x mala"])))
    assert FC.comando(reg, None) == 1
    out = capsys.readouterr().out
    assert out.splitlines()[0] == FC.ENCABEZADO and "x mala" in out
