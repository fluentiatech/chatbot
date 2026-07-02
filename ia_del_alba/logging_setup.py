"""Configuración de logging con request-id.

Cada petición HTTP recibe un identificador corto que se inyecta en todas las
líneas de log de esa petición (vía contextvar), para poder seguir el rastro de
una consulta concreta cuando hay tráfico y varios workers.
"""
from __future__ import annotations

import contextvars
import logging

from .config import settings

# Identificador de la petición en curso (por tarea async).
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


def setup_logging() -> None:
    handler = logging.StreamHandler()
    handler.addFilter(_RequestIdFilter())
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    ))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(settings.log_level.upper())
    # Nuestros loggers heredan del root; bajamos el ruido de librerías.
    logging.getLogger("httpx").setLevel(logging.WARNING)
