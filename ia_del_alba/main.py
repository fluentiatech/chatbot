"""Arranque del servidor (API + front).

    python -m ia_del_alba.main

Fija el SelectorEventLoop ANTES de iniciar uvicorn (en Windows el Proactor por
defecto no es compatible con psycopg async) y fuerza loop="asyncio" para que
uvicorn no lo sustituya. Una vez arrancado: http://localhost:8000/
"""
from __future__ import annotations

import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import uvicorn  # noqa: E402  (después de fijar la política)


def run(host: str = "127.0.0.1", port: int = 8000) -> None:
    # Creamos NOSOTROS el loop (con la política Selector ya fijada arriba) y
    # arrancamos con Server.serve(), que se ejecuta sobre ese loop en vez de
    # crear uno nuevo Proactor como hace uvicorn.run() en Windows.
    config = uvicorn.Config("ia_del_alba.api.app:app", host=host, port=port, loop="asyncio")
    server = uvicorn.Server(config)
    asyncio.run(server.serve())


if __name__ == "__main__":
    run()
