"""Planificador de retrieval (§5.1). El retrieval es CÓDIGO, no lenguaje natural.

Un clasificador ligero (gemini-2.5-flash-lite) convierte la pregunta en filtros
estructurados y, usando el historial, reescribe follow-ups ("¿y cuánto cuesta?")
en una consulta autónoma para que la búsqueda funcione. También decide el tier
de modelo de generación (factual vs síntesis).

Tiene fallback heurístico: si el clasificador falla, no se cae el sistema.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from google.genai import types
from pydantic import BaseModel, Field

from ..config import settings
from ..domain.enums import SourceType
from ..gemini_client import call_gemini, get_client

_VALID_TYPES = {t.value for t in SourceType}


@dataclass
class RetrievalPlan:
    standalone_query: str
    source_types: list[str] | None        # None → buscar en todo el corpus
    season: str | None
    is_factual_lookup: bool
    needs_synthesis: bool
    is_listing: bool = False              # enumeración/agregación → recall amplio
    hypothetical_answer: str = ""         # HyDE: para el embedding denso
    notes: list[str] = field(default_factory=list)


class _PlanSchema(BaseModel):
    standalone_query: str = Field(description="La pregunta reescrita de forma autónoma, sin pronombres ni referencias al historial.")
    source_types: list[str] = Field(default_factory=list, description="Tipos relevantes; vacío = todos.")
    season: str | None = Field(default=None, description="'actual', una temporada '2024-25', o null.")
    is_factual_lookup: bool = Field(description="True si es un dato puntual/FAQ.")
    needs_synthesis: bool = Field(description="True si requiere comparar, resumir o narrar.")
    is_listing: bool = Field(default=False, description="True si pide enumerar o contar varios elementos (en qué partidos marcó X, cuántos goles, lista de, todos los, cuáles...).")
    hypothetical_answer: str = Field(default="", description="Una respuesta BREVE y plausible (1-2 frases) redactada como si fuera un fragmento de la base de conocimiento del club (afirmaciones, no preguntas). Sirve para la búsqueda; puede inventar detalles concretos, no pasa nada.")


_SYSTEM = """Eres el planificador de búsqueda del asistente del Albacete Balompié.
Clasificas la pregunta del usuario para guiar una búsqueda en base de datos. NO la respondes.

Tipos de contenido disponibles (source_type):
- historia: fundación, hitos, palmarés
- estadio: Carlos Belmonte, aforo, accesos, cómo llegar
- normativa: reglamento de abonos, precios, tienda, condiciones
- faq: preguntas frecuentes
- jugador: ficha, dorsal, posición, nacionalidad
- plantilla: composición del equipo
- clasificacion: posición, puntos en la liga
- partido: crónica, resultado, rival, jornada, árbitro, dónde verlo
- noticia: comunicados, actualidad, fichajes

Reglas:
- Reescribe la pregunta de forma AUTÓNOMA usando el historial (resuelve "y eso", "y el siguiente", etc.).
- source_types: incluye solo los relevantes. Si la pregunta es genérica, déjalo vacío.
- season:
  · Preguntas sobre el CALENDARIO o partidos FUTUROS/próxima temporada ("cuándo juega",
    "contra quién juega", "próximo partido", "primer partido de la temporada", "calendario")
    → season "2026-27" (la temporada que viene, aún sin jugar).
    Un verbo en PRESENTE o FUTURO ("juega", "jugará", "se enfrenta", "recibe", "visita")
    indica CALENDARIO → season "2026-27", AUNQUE mencione una jornada concreta.
  · Preguntas sobre RESULTADOS ya jugados o estadísticas de la última campaña, en PASADO
    ("qué resultado", "cómo quedó", "qué pasó", "quién marcó", "cuántos goles esta temporada")
    → season "2025-26" (la última temporada jugada), salvo que se nombre otra.
  · Si nombra una temporada concreta, úsala.
  · Si es atemporal —historia, estadio, leyendas, abonos, "de todos los tiempos", récords
    históricos— pon null. Ante la duda, null.
  · season SOLO puede valer una de estas: "2026-27", "2025-26", "2022-23" o null. NUNCA
    inventes otro año que no esté en esa lista.
- is_factual_lookup: dato concreto (precio, resultado, dorsal, horario, árbitro).
- needs_synthesis: True SOLO si hay que comparar explícitamente DOS o más entidades
  ("compara a X con Y") o narrar una trayectoria/carrera completa con matices. Para
  datos puntuales, listas, rankings ("los mejores de la historia") o resúmenes
  sencillos, déjalo en False: los resuelve bien un modelo más barato.
- is_listing: pide enumerar o contar VARIOS elementos repartidos en muchos documentos
  ("en qué partidos marcó X", "cuántos goles lleva", "lista de jugadores", "todos los
  partidos contra Y", "cuáles fueron las victorias"). Estas necesitan recuperar muchos
  partidos, no solo uno.
- hypothetical_answer: redacta una respuesta breve y plausible (1-2 frases) en el ESTILO
  de los fragmentos del club (afirmaciones con nombres, cifras y fechas concretas). No
  importa si inventas datos: solo se usa para acercar la búsqueda a los documentos
  reales, no se muestra al usuario. Ej.: para "¿quién marcó contra el Madrid?" → "El
  Albacete Balompié venció 3-2 al Real Madrid con goles de sus delanteros en la Copa del
  Rey"."""


def _heuristic_plan(query: str) -> RetrievalPlan:
    q = query.lower()
    types: list[str] = []
    rules = {
        "abono": "normativa", "precio": "normativa", "cuesta": "normativa", "carnet": "normativa",
        "estadio": "estadio", "belmonte": "estadio", "llego": "estadio", "aparc": "estadio",
        "fund": "historia", "histor": "historia", "palmar": "historia",
        "clasific": "clasificacion", "puntos": "clasificacion", "posición": "clasificacion",
        "partido": "partido", "resultado": "partido", "árbitro": "partido", "tele": "partido", "ver": "partido",
        "fichaje": "noticia", "fich": "noticia", "comunicado": "noticia",
        "jugador": "jugador", "dorsal": "jugador", "plantilla": "plantilla",
    }
    for kw, st in rules.items():
        if kw in q and st not in types:
            types.append(st)
    listing = any(k in q for k in (
        "en qué partidos", "en que partidos", "cuántos", "cuantos", "cuáles", "cuales",
        "todos los", "todas las", "lista", "qué partidos", "que partidos",
    ))
    return RetrievalPlan(
        standalone_query=query,
        source_types=types or None,
        season=None,
        is_factual_lookup=True,
        needs_synthesis=False,
        is_listing=listing,
        notes=["plan heurístico (fallback)"],
    )


_KNOWN_SEASONS = {s.strip() for s in settings.known_seasons.split(",") if s.strip()}


def _resolve_season(season: str | None) -> str | None:
    """Resuelve y VALIDA la temporada. 'actual' → temporada actual. Cualquier
    valor que no exista en el corpus (p. ej. un año inventado por el modelo) → None
    (sin filtro), para no vaciar la búsqueda por una temporada inexistente."""
    if not season:
        return None
    if season.strip().lower() == "actual":
        return settings.current_season
    return season if season in _KNOWN_SEASONS else None


async def plan_retrieval(query: str, history: list[dict] | None = None) -> RetrievalPlan:
    history = history or []
    hist_text = "\n".join(f"{m['role']}: {m['content']}" for m in history[-6:])
    contents = (
        (f"HISTORIAL RECIENTE:\n{hist_text}\n\n" if hist_text else "")
        + f"PREGUNTA ACTUAL: {query}"
    )
    try:
        resp = await call_gemini(lambda: get_client().aio.models.generate_content(
            model=settings.gen_model_classifier,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=_SYSTEM,
                response_mime_type="application/json",
                response_schema=_PlanSchema,
                temperature=0.0,
                max_output_tokens=450,
            ),
        ))
        parsed: _PlanSchema = resp.parsed
        valid = [t for t in parsed.source_types if t in _VALID_TYPES]
        return RetrievalPlan(
            standalone_query=parsed.standalone_query or query,
            source_types=valid or None,
            season=_resolve_season(parsed.season),
            is_factual_lookup=parsed.is_factual_lookup,
            needs_synthesis=parsed.needs_synthesis,
            is_listing=parsed.is_listing,
            hypothetical_answer=parsed.hypothetical_answer or "",
        )
    except Exception as exc:  # noqa: BLE001 — degradación elegante, no caída
        plan = _heuristic_plan(query)
        plan.notes.append(f"clasificador no disponible: {type(exc).__name__}")
        return plan
