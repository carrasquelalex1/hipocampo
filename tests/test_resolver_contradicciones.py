"""Resolución de contradicciones en búsqueda (regla 2026-12-15).

Cuando una búsqueda trae juntos un recuerdo viejo y el que lo contradice
(enlace 'contradicts'), se conserva solo el vigente: juez TypeSafe→classifier
(Choice A/B/ambos/ninguno con confianza mínima) y fallback heurístico
(fecha/id/marca SUPERA). Advisory: si falla o hay ciclo, no elimina nada.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hipocampo_search as hs


class FakeCur:
    def __init__(self, rows):
        self.rows = rows
        self.queries = []

    def execute(self, sql, args=None):
        self.queries.append((sql, args))

    def fetchall(self):
        return self.rows


def _res(mid, fecha, contenido="texto", score=50.0):
    return {
        "id": f"v{mid}",
        "tabla": "memoria_vectorial",
        "score": score,
        "contenido": contenido,
        "metadatos": {"date": fecha},
    }


@pytest.fixture(autouse=True)
def _limpiar_cache(monkeypatch):
    hs._CONTRADICCIONES_CACHE.clear()
    monkeypatch.delenv("HIPOCAMPO_RESOLVER_CONTRADICCIONES", raising=False)
    monkeypatch.setenv("HIPOCAMPO_CONTRADICCIONES_MIN_CONF", "0.6")


def test_pares_solo_si_ambos_estan_en_resultados():
    res = [_res(5696, "2026-12-03"), _res(4229, "2026-11-17"), _res(1, "2026-01-01")]
    cur = FakeCur([("5696", "4229", 0.689), ("5696", "9999", 0.5)])
    pares = hs._pares_contradictorios(cur, res)
    assert pares == [(5696, 4229, 0.689)]


def test_heuristico_fecha_mas_reciente_gana():
    viejo = _res(4229, "2026-11-17")
    nuevo = _res(5696, "2026-12-03")
    assert hs._ganador_heuristico(viejo, nuevo) == 5696
    assert hs._ganador_heuristico(nuevo, viejo) == 5696


def test_heuristico_empate_fecha_gana_id_mayor():
    a = _res(4229, "2026-11-17")
    b = _res(5696, "2026-11-17")
    assert hs._ganador_heuristico(a, b) == 5696


def test_heuristico_respeta_marca_superada():
    viejo = _res(760, "2026-08-21", contenido="[SUPERADA por #761 — merge completado] texto")
    nuevo = _res(761, "2026-08-21", contenido="MERGE COMPLETADO")
    # Aunque el id/fecha no decida, la marca explícita manda
    assert hs._ganador_heuristico(viejo, nuevo) == 761


def test_sin_juez_elimina_viejo_y_anota_vigente(monkeypatch):
    monkeypatch.setattr(hs, "_juicio_vigencia_pares", lambda *a, **k: None)
    res = [_res(5696, "2026-12-03"), _res(4229, "2026-11-17")]
    cur = FakeCur([("5696", "4229", 0.689)])
    meta = {}
    out = hs._resolver_contradicciones(res, cur, _meta=meta)
    assert [r["id"] for r in out] == ["v5696"]
    assert out[0]["corrige_a"] == [4229]
    assert meta["superseded"] == [{"omitido": 4229, "vigente": 5696}]


def test_juez_confiado_sobreescribe_heuristica(monkeypatch):
    # Par (A=5696, B=4229): el juez dice que B (el viejo) es el vigente
    monkeypatch.setattr(hs, "_juicio_vigencia_pares", lambda *a, **k: {0: {"choice": "B", "confidence": 0.91}})
    res = [_res(5696, "2026-12-03"), _res(4229, "2026-11-17")]
    cur = FakeCur([("5696", "4229", 0.689)])
    meta = {}
    out = hs._resolver_contradicciones(res, cur, _meta=meta)
    assert [r["id"] for r in out] == ["v4229"]
    assert out[0]["corrige_a"] == [5696]
    assert meta["contradicciones_resueltas"][0]["via"] == "juez"


def test_juez_poca_confianza_cae_a_heuristica(monkeypatch):
    monkeypatch.setattr(hs, "_juicio_vigencia_pares", lambda *a, **k: {0: {"choice": "B", "confidence": 0.3}})
    res = [_res(5696, "2026-12-03"), _res(4229, "2026-11-17")]
    cur = FakeCur([("5696", "4229", 0.689)])
    meta = {}
    out = hs._resolver_contradicciones(res, cur, _meta=meta)
    assert [r["id"] for r in out] == ["v5696"]
    assert meta["contradicciones_resueltas"][0]["via"] == "heuristica"


def test_juez_ambos_conserva_los_dos(monkeypatch):
    monkeypatch.setattr(hs, "_juicio_vigencia_pares", lambda *a, **k: {0: {"choice": "ambos", "confidence": 0.85}})
    res = [_res(5696, "2026-12-03"), _res(4229, "2026-11-17")]
    cur = FakeCur([("5696", "4229", 0.689)])
    meta = {}
    out = hs._resolver_contradicciones(res, cur, _meta=meta)
    assert [r["id"] for r in out] == ["v5696", "v4229"]
    assert "superseded" not in meta
    assert meta["contradicciones_ambas"] == [[5696, 4229]]


def test_desactivable_por_env(monkeypatch):
    monkeypatch.setenv("HIPOCAMPO_RESOLVER_CONTRADICCIONES", "0")
    res = [_res(5696, "2026-12-03"), _res(4229, "2026-11-17")]
    cur = FakeCur([("5696", "4229", 0.689)])
    out = hs._resolver_contradicciones(res, cur)
    assert len(out) == 2


def test_sin_enlaces_no_toca_nada():
    res = [_res(5696, "2026-12-03"), _res(4229, "2026-11-17")]
    cur = FakeCur([])
    meta = {}
    out = hs._resolver_contradicciones(res, cur, _meta=meta)
    assert out is res
    assert "superseded" not in meta


def test_cadena_viejo_mid_nuevo_conserva_solo_nuevo(monkeypatch):
    monkeypatch.setattr(hs, "_juicio_vigencia_pares", lambda *a, **k: None)
    res = [_res(3, "2026-12-03"), _res(2, "2026-11-01"), _res(1, "2026-10-01")]
    cur = FakeCur([("3", "2", 0.8), ("2", "1", 0.8)])
    meta = {}
    out = hs._resolver_contradicciones(res, cur, _meta=meta)
    assert [r["id"] for r in out] == ["v3"]
    assert out[0]["corrige_a"] == [1, 2]
    assert {s["omitido"] for s in meta["superseded"]} == {1, 2}


def test_formateo_compacto_anota_y_resume_superseded():
    res = [_res(5696, "2026-12-03")]
    res[0]["corrige_a"] = [4229]
    res[0]["match_reason"] = ["léxico"]
    txt = hs.formatear_compacto(
        res,
        "consulta",
        total=1,
        superseded=[{"omitido": 4229, "vigente": 5696}],
    )
    assert "vigente: corrige/supera a #4229" in txt
    assert "♻️ 1 recuerdo(s) desactualizado(s) omitido(s) por contradicción: #4229→#5696" in txt


def test_formateo_json_expone_supersedes_y_superseded():
    res = [_res(5696, "2026-12-03")]
    res[0]["corrige_a"] = [4229]
    payload = json.loads(hs.formatear_json(res, "consulta", total=1, superseded=[{"omitido": 4229, "vigente": 5696}]))
    assert payload["results"][0]["supersedes"] == [4229]
    assert payload["superseded"] == [{"omitido": 4229, "vigente": 5696}]
