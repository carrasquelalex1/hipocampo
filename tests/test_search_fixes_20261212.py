"""Regresiones de los arreglos del 2026-12-12.

- Filtros de fecha por argumento normalizados (antes "29d" devolvía 0).
- Penalización de code_snippet en búsquedas generales.
- Deduplicación de contenido idéntico en la respuesta.
- Decaimiento temporal consciente del tipo de memoria.
"""

import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hipocampo_search as hs


def test_fecha_filtro_normaliza_relativas():
    assert hs._fecha_filtro("29d") == str(date.today() - timedelta(days=29))
    assert hs._fecha_filtro("30d") == str(date.today() - timedelta(days=30))
    assert hs._fecha_filtro("today") == str(date.today())
    assert hs._fecha_filtro("2026-11-28") == "2026-11-28"


def test_penaliza_codigo_indexado(monkeypatch):
    monkeypatch.delenv("HIPOCAMPO_PENAL_CODIGO", raising=False)
    res = [
        {"id": "v1", "score": 100.0, "metadatos": {"type": "code_snippet"}},
        {"id": "v2", "score": 100.0, "metadatos": {"type": "event"}},
    ]
    out = hs._penalizar_codigo_indexado(res, {})
    assert out[0]["score"] == 75.0
    assert out[1]["score"] == 100.0
    assert "código atenuado" in out[0]["match_reason"]


def test_no_penaliza_cuando_se_pide_code_snippet():
    res = [{"id": "v1", "score": 100.0, "metadatos": {"type": "code_snippet"}}]
    out = hs._penalizar_codigo_indexado(res, {"memory_type": "code_snippet"})
    assert out[0]["score"] == 100.0


def test_penalizacion_configurable(monkeypatch):
    monkeypatch.setenv("HIPOCAMPO_PENAL_CODIGO", "1.0")
    res = [{"id": "v1", "score": 100.0, "metadatos": {"type": "code_snippet"}}]
    assert hs._penalizar_codigo_indexado(res, {})[0]["score"] == 100.0


def test_deduplicar_resultados_conserva_el_mejor():
    res = [
        {"id": "a", "contenido": "mismo texto", "score": 90},
        {"id": "b", "contenido": "mismo texto", "score": 80},
        {"id": "c", "contenido": "otro texto", "score": 70},
    ]
    out = hs._deduplicar_resultados(res)
    assert [r["id"] for r in out] == ["a", "c"]


def test_time_decay_por_tipo(monkeypatch):
    monkeypatch.delenv("HIPOCAMPO_TIME_DECAY", raising=False)
    assert hs._time_decay(5) == 1.0
    assert hs._time_decay(60, tipo="code_snippet") == 0.10
    assert hs._time_decay(60, nivel="automatica") == 0.80
    assert hs._time_decay(60, nivel="semantica") == 0.70
    assert hs._time_decay(60, nivel="episodica") >= 0.30


def test_time_decay_desactivable(monkeypatch):
    monkeypatch.setenv("HIPOCAMPO_TIME_DECAY", "0")
    assert hs._time_decay(365) == 1.0
