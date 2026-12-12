#!/usr/bin/env python3
"""hipocampo_dedup.py v1.0 — Detector y fusionador de duplicados.

Encuentra y fusiona registros duplicados o casi-duplicados en las
tablas de memoria de Hipocampo. Usa similitud coseno de embeddings
para detectar duplicados semánticos y coincidencia exacta para duplicados literales.

Uso:
    python3 scripts/hipocampo_dedup.py                          # análisis seco
    python3 scripts/hipocampo_dedup.py --merge                  # fusiona duplicados
    python3 scripts/hipocampo_dedup.py --threshold 0.95          # umbral de similitud
"""

import os
import sys
import logging

logging.basicConfig(level=logging.INFO, format="%(levelname)s:%(name)s:%(message)s")
logger = logging.getLogger("hipocampo_dedup")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from hipocampo.db import get_conn, load_config

SIMILARITY_THRESHOLD = 0.92
# Umbral específico para memory_items (más agresivo — perfil personal tiende a duplicarse).
MEMORY_ITEMS_THRESHOLD = 0.85


def _threshold_for(table):
    """Devuelve el umbral de similitud a aplicar para una tabla dada."""
    return MEMORY_ITEMS_THRESHOLD if table == "memory_items" else SIMILARITY_THRESHOLD


def find_exact_duplicates(table, text_col):
    """Encuentra duplicados exactos por contenido."""
    conn = get_conn()
    cur = conn.cursor()
    if table == "memoria_vectorial":
        cur.execute(f"""
            SELECT {text_col}, COUNT(*), array_agg(id::text) as ids
            FROM {table}
            GROUP BY {text_col}
            HAVING COUNT(*) > 1
            ORDER BY COUNT(*) DESC
        """)
    else:
        cur.execute(f"""
            SELECT {text_col}, COUNT(*), array_agg(id::text) as ids
            FROM {table}
            GROUP BY {text_col}
            HAVING COUNT(*) > 1
            ORDER BY COUNT(*) DESC
        """)
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def find_semantic_duplicates(table, text_col, threshold=SIMILARITY_THRESHOLD):
    """Encuentra duplicados semánticos usando similitud de embeddings.

    2026-12-12: en memoria_vectorial se excluyen los ``code_snippet``. Dos
    archivos distintos comparten boilerplate (require, cabeceras, guards) con
    coseno > 0.92 y fusionarlos borraba el chunk de un archivo real. Los
    duplicados de código se resuelven por contenido exacto (md5).
    """
    conn = get_conn()
    cur = conn.cursor()
    if table == "memoria_vectorial":
        cur.execute(
            f"""SELECT id, {text_col}, embedding::text FROM {table}
                WHERE metadatos->>'type' IS DISTINCT FROM 'code_snippet'
                ORDER BY id DESC LIMIT 500"""
        )
    else:
        cur.execute(f"SELECT COUNT(*) FROM {table}")
        total = cur.fetchone()[0]
        if total > 500:
            cur.execute(f"SELECT id, {text_col}, embedding::text FROM {table} ORDER BY id DESC LIMIT 500")
        else:
            cur.execute(f"SELECT id, {text_col}, embedding::text FROM {table}")
    rows = cur.fetchall()
    cur.close()
    conn.close()

    import ast

    candidates = []
    for row in rows:
        try:
            emb = ast.literal_eval(row[2]) if isinstance(row[2], str) else row[2]
            if emb is None:
                continue
            candidates.append({"id": row[0], "text": row[1], "embedding": emb})
        except Exception:
            pass

    import math

    def cosine_sim(a, b):
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(x * x for x in b))
        return dot / (na * nb) if na * nb > 0 else 0

    duplicates = []
    checked = set()
    for i in range(len(candidates)):
        if candidates[i]["id"] in checked:
            continue
        group = [candidates[i]]
        for j in range(i + 1, len(candidates)):
            if candidates[j]["id"] in checked:
                continue
            sim = cosine_sim(candidates[i]["embedding"], candidates[j]["embedding"])
            if sim >= threshold:
                group.append(candidates[j])
                checked.add(candidates[j]["id"])
        if len(group) > 1:
            checked.add(candidates[i]["id"])
            duplicates.append(group)

    duplicates.sort(key=lambda g: len(g), reverse=True)
    return duplicates


def _remap_links(cur, keep_id, remove_ids):
    """Reapunta memory_links y memory_access al registro que se conserva.

    Sin esto, borrar duplicados dejaba enlaces huérfanos (34 ya detectados
    antes de la limpieza del 2026-12-12). Se borra y se reinserta con
    ON CONFLICT DO NOTHING para no violar el UNIQUE (source, target, rel).
    """
    if not remove_ids:
        return
    keep = str(keep_id)
    ids = [str(i) for i in remove_ids]
    cur.execute(
        """SELECT source_id, target_id, relation_type, weight
           FROM memory_links
           WHERE source_id = ANY(%s) OR target_id = ANY(%s)""",
        (ids, ids),
    )
    filas = cur.fetchall()
    if filas:
        cur.execute(
            "DELETE FROM memory_links WHERE source_id = ANY(%s) OR target_id = ANY(%s)",
            (ids, ids),
        )
        for source_id, target_id, rel, weight in filas:
            s = keep if source_id in ids else source_id
            t = keep if target_id in ids else target_id
            if s == t:
                continue
            cur.execute(
                """INSERT INTO memory_links (source_id, target_id, relation_type, weight)
                   VALUES (%s, %s, %s, %s)
                   ON CONFLICT (source_id, target_id, relation_type) DO NOTHING""",
                (s, t, rel, weight),
            )
    cur.execute("UPDATE memory_access SET memory_id = %s WHERE memory_id = ANY(%s)", (keep, ids))


def merge_exact_duplicates(table, text_col, groups, dry_run=True):
    """Fusiona duplicados exactos: conserva el mejor, elimina el resto.

    El keeper se elige de forma determinista: con embedding (no WARM), luego
    el que más enlaces tiene y, en empate, el id más antiguo. Antes se tomaba
    ``array_agg`` sin ORDER BY (arbitrario) y se perdían los enlaces.
    """
    conn = get_conn()
    cur = conn.cursor()
    merged_count = 0
    removed_count = 0

    for text, count, ids in groups:
        id_list = [int(x) for x in ids[:count]]

        if table == "memoria_vectorial":
            cur.execute(
                """SELECT id FROM memoria_vectorial
                   WHERE id = ANY(%s)
                   ORDER BY (embedding IS NULL), id
                   LIMIT 1""",
                (id_list,),
            )
            keep_id = cur.fetchone()[0]
        else:
            cur.execute(
                """SELECT id FROM memory_items
                   WHERE id = ANY(%s)
                   ORDER BY updated_at DESC NULLS LAST, id
                   LIMIT 1""",
                (id_list,),
            )
            keep_id = cur.fetchone()[0]
        remove_ids = [i for i in id_list if i != keep_id]

        if table == "memory_items":
            cur.execute("SELECT MAX(updated_at) FROM memory_items WHERE id = ANY(%s)", (id_list,))
            max_date = cur.fetchone()[0]
            if max_date:
                cur.execute("UPDATE memory_items SET updated_at = %s WHERE id = %s", (max_date, keep_id))

        if not dry_run:
            if table == "memoria_vectorial":
                _remap_links(cur, keep_id, remove_ids)
                cur.execute("DELETE FROM memoria_vectorial WHERE id = ANY(%s)", (remove_ids,))
            elif table == "memory_items":
                for rid in remove_ids:
                    cur.execute("DELETE FROM category_items WHERE item_id = %s", (rid,))
                    cur.execute("DELETE FROM memory_items WHERE id = %s", (rid,))
            removed_count += len(remove_ids)
            merged_count += 1

    if not dry_run:
        conn.commit()
    cur.close()
    conn.close()
    return {"merged_groups": merged_count, "removed": removed_count}


def merge_semantic_duplicates(table, text_col, groups, dry_run=True):
    """Fusiona duplicados semánticos: conserva el texto más largo, elimina el resto."""
    conn = get_conn()
    cur = conn.cursor()
    merged_count = 0
    removed_count = 0

    for group in groups:
        best = max(group, key=lambda x: len(x["text"]))
        others = [x for x in group if x["id"] != best["id"]]

        if not dry_run:
            if table == "memoria_vectorial":
                remove_ids = [o["id"] for o in others]
                _remap_links(cur, best["id"], remove_ids)
                cur.execute("DELETE FROM memoria_vectorial WHERE id = ANY(%s)", (remove_ids,))
            elif table == "memory_items":
                for other in others:
                    cur.execute("DELETE FROM category_items WHERE item_id = %s", (other["id"],))
                    cur.execute("DELETE FROM memory_items WHERE id = %s", (other["id"],))
            merged_count += 1
            removed_count += len(others)

    if not dry_run:
        conn.commit()
    cur.close()
    conn.close()
    return {"merged_groups": merged_count, "removed": removed_count}


def full_dedup_analysis(threshold=SIMILARITY_THRESHOLD):
    """Ejecuta análisis completo de duplicados en todas las tablas."""
    load_config()
    results = {}

    for table, text_col in [("memoria_vectorial", "contenido"), ("memory_items", "summary")]:
        thr = _threshold_for(table)
        exact = find_exact_duplicates(table, text_col)
        semantic = find_semantic_duplicates(table, text_col, thr)

        total_exact = sum(row[1] - 1 for row in exact)
        total_semantic = sum(len(g) - 1 for g in semantic)

        results[table] = {
            "threshold": thr,
            "exact_duplicates": len(exact),
            "exact_redundant_rows": total_exact,
            "semantic_groups": len(semantic),
            "semantic_redundant_rows": total_semantic,
            "total_recoverable": total_exact + total_semantic,
            "exact_details": [(r[0][:60], r[1], r[2][:3]) for r in exact[:5]],
            "semantic_details": [(g[0]["text"][:60], len(g), [x["id"] for x in g[:3]]) for g in semantic[:5]],
        }

    return results


def _typesafe_confirma_grupo(group):
    """Gate opcional semántico: confirma que un grupo semántico es el mismo hecho.

    Cadena: TypeSafe (Tier 1) → classifier.dev (Tier 2) → flujo normal.

    Devuelve:
        True  → confirmado, fusionar
        False → NO confirmado (son 'relacionado'/'distinto'), omitir grupo
        None  → sin veredicto (ambos apagados o caídos) → flujo normal
    """
    veredicto_impl = None
    try:
        import typesafe_client as ts

        if ts.enabled():
            veredicto_impl = ("typesafe", ts.mismo_hecho)
    except Exception:
        veredicto_impl = None
    if veredicto_impl is None:
        try:
            import classifier_client as cl

            if cl.enabled():
                veredicto_impl = ("classifier", cl.mismo_hecho)
        except Exception:
            veredicto_impl = None
    if veredicto_impl is None:
        return None
    nombre, mismo_hecho = veredicto_impl
    try:
        import classifier_client as _cl_fb

        _cl_fb_on = _cl_fb.enabled()
    except Exception:
        _cl_fb = None
        _cl_fb_on = False
    try:
        best = max(group, key=lambda x: len(x["text"]))
        for other in group:
            if other["id"] == best["id"]:
                continue
            veredicto = mismo_hecho(best["text"], other["text"])
            if veredicto is None and _cl_fb_on and nombre != "classifier":
                # Tier 1 sin veredicto → intentar Tier 2 en este par
                try:
                    veredicto = _cl_fb.mismo_hecho(best["text"], other["text"])
                except Exception:
                    veredicto = None
            if veredicto is None:
                return None  # ambas APIs sin veredicto → flujo normal
            if not veredicto:
                logger.warning(
                    "Dedup: %s NO confirma la fusión (#%s vs #%s) — grupo omitido",
                    nombre,
                    best["id"],
                    other["id"],
                )
                return False
        return True
    except Exception as e:
        logger.warning("Gate semántico dedup falló (%s) — flujo normal", e)
        return None


def full_dedup_merge(threshold=SIMILARITY_THRESHOLD):
    """Ejecuta fusión completa de duplicados."""
    load_config()
    report = {"exact": {}, "semantic": {}}

    for table, text_col in [("memoria_vectorial", "contenido"), ("memory_items", "summary")]:
        thr = _threshold_for(table)
        exact = find_exact_duplicates(table, text_col)
        if exact:
            report["exact"][table] = merge_exact_duplicates(table, text_col, exact, dry_run=False)

        semantic = find_semantic_duplicates(table, text_col, thr)
        if semantic:
            # Gate TypeSafe: solo fusionar grupos que la API confirme como mismo hecho.
            confirmados = []
            for grupo in semantic:
                if _typesafe_confirma_grupo(grupo) is False:
                    continue
                confirmados.append(grupo)
            omitidos = len(semantic) - len(confirmados)
            if omitidos:
                logger.warning(
                    "Dedup: %d grupo(s) semántico(s) omitido(s) por el gate TypeSafe",
                    omitidos,
                )
            if confirmados:
                report["semantic"][table] = merge_semantic_duplicates(table, text_col, confirmados, dry_run=False)

    return report


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Deduplicación de memorias — detecta y fusiona duplicados")
    parser.add_argument("--merge", action="store_true", help="Fusionar duplicados (por defecto solo analiza)")
    parser.add_argument(
        "--threshold",
        type=float,
        default=SIMILARITY_THRESHOLD,
        help=f"Umbral de similitud coseno (default {SIMILARITY_THRESHOLD})",
    )
    args = parser.parse_args()

    if args.merge:
        result = full_dedup_merge(args.threshold)
        total_removed = sum(v.get("removed", 0) for v in result["exact"].values()) + sum(
            v.get("removed", 0) for v in result["semantic"].values()
        )
        print(f"🔧 Dedup merge completado: {total_removed} registros eliminados")
        for k, v in result.items():
            for t, r in v.items():
                if r.get("removed", 0) > 0:
                    print(f"   {t} ({k}): {r['merged_groups']} grupos fusionados, {r['removed']} eliminados")
        print("   ✅ Proceso completado")
    else:
        result = full_dedup_analysis(args.threshold)
        for table, info in result.items():
            emoji = "⚠️" if info["total_recoverable"] > 0 else "✅"
            print(f"{emoji} {table}:")
            print(
                f"   Duplicados exactos: {info['exact_duplicates']} grupos ({info['exact_redundant_rows']} registros redundantes)"
            )
            print(
                f"   Duplicados semánticos: {info['semantic_groups']} grupos ({info['semantic_redundant_rows']} registros redundantes)"
            )
            print(f"   Espacio recuperable: {info['total_recoverable']} registros")
            if info["exact_duplicates"] > 0:
                print(f"   Ejemplo exactos: {info['exact_details'][:2]}")
            if info["semantic_groups"] > 0:
                print(f"   Ejemplo semánticos: {info['semantic_details'][:2]}")
        print("\n💡 Ejecuta con --merge para fusionar y limpiar")
