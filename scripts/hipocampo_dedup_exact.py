#!/usr/bin/env python3
"""hipocampo_dedup_exact.py — Limpieza de duplicados exactos por archivo.

Deduplica memoria_vectorial usando una clave SEGURA:
    (tipo, project_path, rel_path, md5(contenido))

No fusiona el mismo contenido entre archivos distintos: dos archivos pueden
compartir una función idéntica y cada chunk sigue siendo útil para su path.

Conserva una fila por grupo con esta prioridad:
    1. no obsoleta
    2. con embedding (evita dejar WARM si hay una HOT)
    3. con más enlaces en memory_links
    4. id más antiguo (estable)

Antes de borrar reapunta memory_links y memory_access al keeper, de modo que
no queden enlaces huérfanos. Los chunks hijos caen por ON DELETE CASCADE.

Uso:
    python3 scripts/hipocampo_dedup_exact.py           # dry-run (default)
    python3 scripts/hipocampo_dedup_exact.py --apply   # ejecuta y hace VACUUM
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from hipocampo.db import get_conn, load_config

GRUPOS_SQL = """
WITH k AS (
  SELECT coalesce(metadatos->>'type', '')        AS tipo,
         coalesce(metadatos->>'project_path', '') AS proj,
         coalesce(metadatos->>'rel_path', '')     AS rel,
         md5(contenido)                           AS h,
         array_agg(id ORDER BY id)                AS ids
  FROM memoria_vectorial
  GROUP BY 1, 2, 3, 4
  HAVING count(*) > 1
)
SELECT tipo, proj, rel, h, ids
FROM k
ORDER BY cardinality(ids) DESC, ids[1]
"""


def _remap_links(cur, keep_id, remove_ids):
    """Reapunta enlaces sin chocar con el UNIQUE (source, target, relation).

    Estrategia: leer los enlaces que tocan a los eliminados, borrarlos,
    recalcular extremos contra el keeper y reinsertar con ON CONFLICT
    DO NOTHING. Un enlace interno (ambos extremos eliminados) se descarta.
    """
    keep = str(keep_id)
    ids = [str(i) for i in remove_ids]
    cur.execute(
        """SELECT source_id, target_id, relation_type, weight
           FROM memory_links
           WHERE source_id = ANY(%s) OR target_id = ANY(%s)""",
        (ids, ids),
    )
    filas = cur.fetchall()
    reinsertadas = 0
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
            reinsertadas += 1
    cur.execute("UPDATE memory_access SET memory_id = %s WHERE memory_id = ANY(%s)", (keep, ids))
    return reinsertadas, cur.rowcount


def dedup_exact(apply: bool = False) -> dict:
    load_config()
    conn = get_conn()
    cur = conn.cursor()
    stats = {
        "groups": 0,
        "removed": 0,
        "links_remapped": 0,
        "access_remapped": 0,
        "chunks_cascaded": 0,
        "by_type": {},
    }
    try:
        cur.execute(GRUPOS_SQL)
        grupos = cur.fetchall()
        stats["groups"] = len(grupos)

        for tipo, _proj, _rel, _h, ids in grupos:
            ids = [int(x) for x in ids]
            cur.execute(
                """SELECT mv.id,
                          ((mv.metadatos->>'status') IS DISTINCT FROM 'obsolete') AS activa,
                          (mv.embedding IS NOT NULL) AS tiene_emb,
                          (SELECT count(*) FROM memory_links ml
                            WHERE ml.source_id = mv.id::text
                               OR ml.target_id = mv.id::text) AS enlaces
                   FROM memoria_vectorial mv
                   WHERE mv.id = ANY(%s)""",
                (ids,),
            )
            filas = cur.fetchall()
            if not filas:
                continue
            keep_id = max(filas, key=lambda r: (bool(r[1]), bool(r[2]), int(r[3]), -int(r[0])))[0]
            remove_ids = [i for i in ids if i != keep_id]
            stats["by_type"][tipo or "(sin tipo)"] = stats["by_type"].get(tipo or "(sin tipo)", 0) + len(remove_ids)

            cur.execute(
                "SELECT count(*) FROM memoria_vectorial_chunks WHERE parent_id = ANY(%s)",
                (remove_ids,),
            )
            stats["chunks_cascaded"] += cur.fetchone()[0]

            if apply:
                remapped, acc = _remap_links(cur, keep_id, remove_ids)
                stats["links_remapped"] += remapped
                stats["access_remapped"] += acc
                cur.execute("DELETE FROM memoria_vectorial WHERE id = ANY(%s)", (remove_ids,))
            stats["removed"] += len(remove_ids)

        if apply:
            conn.commit()
            conn.autocommit = True  # VACUUM no puede correr dentro de una transacción
            cur.execute("VACUUM ANALYZE memoria_vectorial")
        else:
            conn.rollback()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()
    return stats


def main():
    parser = argparse.ArgumentParser(description="Dedup exacto de Hipocampo por archivo")
    parser.add_argument("--apply", action="store_true", help="Ejecutar (por defecto solo analiza)")
    args = parser.parse_args()

    stats = dedup_exact(apply=args.apply)
    modo = "APLICADO" if args.apply else "DRY-RUN (sin cambios)"
    print(f"🧹 Dedup exacto — {modo}")
    print(f"   Grupos: {stats['groups']}")
    print(f"   Filas a eliminar/eliminadas: {stats['removed']}")
    print(f"   Chunks hijos (CASCADE): {stats['chunks_cascaded']}")
    if args.apply:
        print(f"   Enlaces remapeados: {stats['links_remapped']}")
        print(f"   Accesos remapeados: {stats['access_remapped']}")
    for tipo, n in sorted(stats["by_type"].items(), key=lambda kv: -kv[1]):
        print(f"     {tipo}: {n}")


if __name__ == "__main__":
    main()
