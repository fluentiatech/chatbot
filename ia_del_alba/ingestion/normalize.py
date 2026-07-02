"""Normalización de texto en la ingesta (§4.1, paso 1).

HTML → texto, colapso de espacios, unicode NFC. Determinista: el mismo texto
de entrada produce siempre la misma salida (clave para el hash idempotente).
"""
from __future__ import annotations

import re
import unicodedata
from html.parser import HTMLParser


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def text(self) -> str:
        return " ".join(self._parts)


def _strip_html(text: str) -> str:
    if "<" not in text or ">" not in text:
        return text
    parser = _TextExtractor()
    parser.feed(text)
    return parser.text()


def normalize(raw: str) -> str:
    text = _strip_html(raw)
    text = unicodedata.normalize("NFC", text)
    # Normaliza saltos de línea: máximo uno doble (separador de párrafos)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    # Limpia espacios al borde de cada línea
    text = "\n".join(line.strip() for line in text.split("\n"))
    return text.strip()


def estimate_tokens(text: str) -> int:
    """Estimación barata de tokens (≈4 chars/token). Suficiente para control de coste."""
    return max(1, len(text) // 4)
