"""Informe de gasto / alerta diaria (control de coste, §10).

Resume el uso de hoy desde query_logs (peticiones, tokens por modelo, tasa de
"no sé") y AVISA si se superan los tokens de `daily_token_alert`. Pensado para
correr a diario (cron / Programador de tareas) y mandar la salida a un correo o
a un canal de alertas.

    python -m ia_del_alba.scripts.spend_report
    python -m ia_del_alba.scripts.spend_report --days 7
"""
from __future__ import annotations

import argparse
import asyncio

from psycopg.rows import dict_row

from ..config import settings
from ..db.pool import close_pool, open_pool, pool


async def _rows(sql: str, *args) -> list[dict]:
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql, args)
            return await cur.fetchall()


async def main(days: int) -> None:
    await open_pool()
    try:
        # Totales de hoy
        today = (await _rows(
            """
            SELECT count(*) AS reqs,
                   COALESCE(sum(input_tokens), 0)  AS inp,
                   COALESCE(sum(output_tokens), 0) AS outp,
                   count(*) FILTER (WHERE answered) AS answered,
                   count(DISTINCT user_id) AS usuarios
            FROM query_logs WHERE created_at >= date_trunc('day', now())
            """))[0]
        total_tok = (today["inp"] or 0) + (today["outp"] or 0)

        print(f"=== HOY ({settings.default_tenant}) ===")
        print(f"  Peticiones: {today['reqs']}  | usuarios únicos: {today['usuarios']}")
        print(f"  Respondidas: {today['answered']}  | 'no sé': {today['reqs'] - today['answered']}")
        print(f"  Tokens: {total_tok:,} (in {today['inp']:,} / out {today['outp']:,})")

        by_model = await _rows(
            """
            SELECT COALESCE(model_used, '(declinado)') AS modelo, count(*) AS reqs,
                   COALESCE(sum(input_tokens + output_tokens), 0) AS tok
            FROM query_logs WHERE created_at >= date_trunc('day', now())
            GROUP BY 1 ORDER BY tok DESC
            """)
        for r in by_model:
            print(f"    - {r['modelo']:24} {r['reqs']:>5} req  {r['tok']:>12,} tok")

        # Alerta
        if total_tok > settings.daily_token_alert:
            print(f"\n  ⚠️  ALERTA: {total_tok:,} tokens hoy supera el umbral "
                  f"({settings.daily_token_alert:,}). Revisa posible abuso o pico de uso.")
        else:
            print(f"\n  OK: por debajo del umbral diario ({settings.daily_token_alert:,} tokens).")

        # Histórico breve
        hist = await _rows(
            """
            SELECT date_trunc('day', created_at)::date AS dia, count(*) AS reqs,
                   COALESCE(sum(input_tokens + output_tokens), 0) AS tok
            FROM query_logs WHERE created_at >= now() - make_interval(days => %s)
            GROUP BY 1 ORDER BY 1 DESC
            """, days)
        print(f"\n=== ÚLTIMOS {days} DÍAS ===")
        for r in hist:
            print(f"  {r['dia']}  {r['reqs']:>5} req  {r['tok']:>12,} tok")
    finally:
        await close_pool()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    args = ap.parse_args()
    asyncio.run(main(args.days))
