"""Evaluador del retrieval (recall@k) sobre el golden set.

Mide, SIN llamar a la generación (barato y determinista), si el retrieval trae
la información correcta:
  - Recall@k: ¿están en el top-k los datos esperados (must_contain) y el
    source_type esperado?
  - Tasa de 'no sé' correcta: ¿declina cuando debe (preguntas fuera de dominio)?

Úsalo tras cada cambio de chunking, embeddings o retrieval para detectar
regresiones antes de que lleguen a producción.

    python -m ia_del_alba.scripts.evaluate
"""
from __future__ import annotations

import asyncio
import json
import unicodedata
from pathlib import Path

from ..config import settings
from ..db.pool import close_pool, open_pool
from ..generation.generate import generate_answer
from ..generation.router import select_model
from ..retrieval.planner import plan_retrieval
from ..retrieval.rerank import passes_threshold, rerank
from ..retrieval.search import search

_DECLINE_MARKERS = ("no dispongo", "no tengo", "no consta", "no encontr", "no figura")

GOLDEN = Path(__file__).resolve().parent.parent / "eval" / "golden.jsonl"


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return s.replace(".", "").replace(",", "")


async def main() -> None:
    cases = [json.loads(l) for l in GOLDEN.read_text(encoding="utf-8").splitlines() if l.strip()]
    await open_pool()
    ok = 0
    fails: list[str] = []
    try:
        for c in cases:
            q = c["query"]
            plan = await plan_retrieval(q, [])
            top_k = settings.listing_top_k if plan.is_listing else None
            chunks = await search(tenant_id=settings.default_tenant, plan=plan, top_k=top_k)

            if c.get("should_decline"):
                # El declino real lo decide la generación con grounding, no el
                # umbral. Generamos y comprobamos que rechaza.
                top = chunks[: settings.listing_max_chunks] if plan.is_listing else rerank(chunks)
                if not passes_threshold(top):
                    passed, detail = True, "declina (umbral)"
                else:
                    gen = await generate_answer(
                        tenant_id=settings.default_tenant, query=q, chunks=top,
                        history=[], model=select_model(plan))
                    declined = any(k in gen.text.lower() for k in _DECLINE_MARKERS)
                    passed = declined
                    detail = "declina (grounding)" if declined else "NO declina (debería)"
            else:
                # Recall puro: ¿está el dato esperado en lo recuperado? (sin umbral)
                blob = _norm(" ".join(ch.content for ch in chunks))
                types = {ch.source_type for ch in chunks}
                miss = [m for m in c.get("must_contain", []) if _norm(m) not in blob]
                type_ok = (c.get("expected_source_type") in types) if c.get("expected_source_type") else True
                passed = not miss and type_ok
                bits = []
                if miss: bits.append(f"falta {miss}")
                if not type_ok: bits.append(f"sin tipo '{c.get('expected_source_type')}'")
                detail = "ok" if passed else ", ".join(bits)

            ok += passed
            print(f"  [{'PASS' if passed else 'FAIL'}] {q[:55]:55}  {detail}")
            if not passed:
                fails.append(q)
    finally:
        await close_pool()

    total = len(cases)
    print(f"\nRecall@k / acierto global: {ok}/{total} = {100*ok/total:.0f}%")
    if fails:
        print("Fallos:")
        for f in fails:
            print(f"  - {f}")


if __name__ == "__main__":
    asyncio.run(main())
