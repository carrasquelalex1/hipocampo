# Reglas de uso del retrieval (MCP Hipocampo)

Guía operativa para consultar el MCP de Hipocampo con precisión y bajo costo. Complementa la referencia de API en `SKILL.md` y el detalle de implementación en `MCP_SEARCH_FASES_1_3_20261020.md`.

## Modelo mental

`search_hipocampo` no es solo búsqueda vectorial. Combina canales con roles distintos:

- **Estructurado** (`code:`, `category:`, `nivel:`, `type:`, `id:`/`#N`, `after:`/`before:`/`since:`, `ids`, fechas): determinista, barato, prioridad máxima cuando hay identificador.
- **Léxico** (GIN/tsvector en español sobre contenido, summary y chunks): rescata coincidencias textuales y frases.
- **Vector** (coseno sobre embeddings de contenido/summary/items): útil para preguntas abiertas por sentido, no para hechos exactos.
- **Fusión**: `score = alpha*vec + (1-alpha)*lex` (configurable; por defecto el config del repo usa `alpha=0.4` vec / `0.6` lex) + boosts de frase/proximidad y decaimiento temporal por tipo/nivel.
- **Rerank** (`auto`/`always`/`never`): reordena solo el top-K que ya entró; no rescata lo que quedó fuera.
- **Resolución de contradicciones**: si un recuerdo y su contradictor llegan juntos, se conserva el vigente.

`get_hipocampo(id)` trae una memoria exacta sin ranking.

## Reglas

1. **Ancla antes que coseno.** Si conoces `code`, ID o fecha, filtra primero. No confirmes un ID con búsqueda semántica.
2. **El vector propone candidatos, no la verdad.** Los embeddings de modelos pequeños comprimen distancias: una similitud coseno de rango medio (p. ej. ~0,40–0,65) es ambigua. Confirma con evidencia léxica/summary/chunk, filtros o lectura del contenido.
3. **Presupuesta latencia y costo.** Conversación: `rerank="auto"`. Bucles/lotes/latencia mínima: `rerank="never"` + filtros estructurados. `always` solo con presupuesto explícito. Evita búsquedas vectoriales en bucles cerrados o justo después de actualizar un documento grande.
4. **Un embedding por pregunta; reutiliza contexto.** Agrupa preguntas atómicas en una sola llamada de juicio y reutiliza lo ya recuperado; no re-embebas la misma consulta para “afinar” wording. Mejora el estado/filtros.
5. **Rerank no rescata lo que no entró.** Si el recuerdo correcto no aparece en el top-K (`rerank_top_k`), cambia de canal, añade un ancla o pagina (`offset`); subir presupuesto de rerank no lo traerá.
6. **No maquilles limitaciones del modelo.** No reescribas memorias ni el eval para ocultar un fallo de embedding; registra la limitación y usa anclas. `embeddings_pendientes=0` no garantiza buen ranking: ante resultados raros, audita contenido + `hipocampo_health`/logs del barredor.

## Verificación

Evalúa cambios de ranking/búsqueda con el set reproducible del repo:

```bash
python3 scripts/hipocampo_eval_search.py --rerank auto --k 5
# o desde otra ruta:
python3 scripts/hipocampo_eval_search.py --cases tests/eval_search_cases.json --rerank auto --k 5
```

Métricas: Recall@K, MRR@K, Top-1. Compara contra una línea base antes de declarar una mejora (`--json-out` / `--baseline`).
