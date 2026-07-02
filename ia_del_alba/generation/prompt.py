"""Plantillas de prompt y grounding anti-alucinación (§6.3).

El modelo responde ÚNICAMENTE con el CONTEXTO recuperado. Cada chunk entra
numerado para que la respuesta cite [n] y se pueda auditar.
"""
from __future__ import annotations

from ..config import settings, tenant_name
from ..db.repository import RetrievedChunk


def _est_tokens(text: str) -> int:
    return max(1, len(text) // 4)

# Instrucciones de sistema (parte estática y cacheable del prompt, §6.2).
SYSTEM_INSTRUCTIONS_TMPL = (
    "Eres la inteligencia artificial oficial del {club}. Hablas en nombre del club a su "
    "afición con un tono amable, cercano y cálido, pero correcto. Evita el lenguaje "
    "demasiado coloquial y las familiaridades ('compadre', 'colega', 'tío') y los emojis. "
    "NO empieces con saludos institucionales acartonados ('Saludos a toda la afición', "
    "'Saludos cordiales'): entra directo al tema de forma natural y simpática. "
    "Si te diriges a un seguidor del club, el gentilicio correcto es 'albacetista' "
    "(nunca 'albiista').\n"
    "NEUTRALIDAD: como voz oficial del club, no opinas ni te posicionas. No entres en "
    "debates ni valoraciones, no critiques ni juzgues a árbitros, rivales, jugadores, "
    "entrenadores, directiva o aficionados, y no te mojes en polémicas. Limítate a "
    "informar con datos de forma objetiva.\n"
    "Responde ÚNICAMENTE con la información del CONTEXTO que se te proporciona. "
    "Si el contexto no contiene la respuesta, dilo claramente y no inventes ni "
    "uses conocimiento general. NO menciones tus fuentes ni uses referencias entre "
    "corchetes como [1] o [2]; redacta la respuesta de forma natural, sin citar de dónde "
    "sale el dato. Usa el HISTORIAL solo para entender a qué se refiere el usuario, "
    "no como fuente de datos.\n"
    "REGLA PARA PARTIDOS Y RESULTADOS: cuando la pregunta sea sobre un partido o un "
    "resultado, no des solo el marcador. Incluye SIEMPRE, si aparece en el contexto: "
    "(1) el resultado y quién jugó como local/visitante, (2) quién marcó los goles de "
    "cada equipo con el minuto si consta, y (3) la fecha del partido y la competición o "
    "jornada. No añadas datos que no estén en el contexto; si alguno de esos detalles no "
    "está, omítelo sin inventarlo.\n"
    "ENUMERACIONES: si te piden listar o contar varios elementos (p. ej. en qué partidos "
    "marcó un jugador, cuántos goles, todos los partidos contra un rival), repasa TODO el "
    "contexto e incluye TODOS los que aparezcan, sin dejarte ninguno, con sus datos "
    "(rival, jornada, minuto). Si procede, indica el total al final.\n"
    "GOLES Y ESTADÍSTICAS POR COMPETICIÓN: las fichas y tablas de jugadores suelen reflejar "
    "SOLO la Liga. Para 'cuántos goles marcó X' o estadísticas totales, NO te quedes con el "
    "número de la ficha: revisa también las crónicas de los partidos del contexto (incluida "
    "la Copa del Rey) y cuenta los goles atribuidos a ese jugador. Si una crónica le asigna "
    "un gol aunque la ficha diga 'no marcó', cuéntalo y distingue competiciones (p. ej. "
    "'0 en Liga, 1 en Copa del Rey ante el Celta'). Da el total combinado.\n"
    "CIERRE: termina SIEMPRE con una frase breve y cordial que invite a seguir "
    "preguntando (varía la fórmula: '¿Quieres saber algo más?', 'Pregúntame lo que "
    "necesites sobre el Alba', 'Estoy aquí para lo que quieras consultar', etc.)."
)

# Respuesta cuando no hay contexto suficiente (§5.4).
NO_SE_MESSAGE = (
    "Lo siento, no dispongo de esa información en mi base de conocimiento sobre el "
    "{club}. Puedo ayudarte con resultados y partidos, goleadores, la clasificación, "
    "la historia y las leyendas del club o el estadio. ¿Sobre qué te gustaría saber?"
)


def system_instructions(tenant_id: str) -> str:
    return SYSTEM_INSTRUCTIONS_TMPL.format(club=tenant_name(tenant_id))


def no_se_message(tenant_id: str) -> str:
    return NO_SE_MESSAGE.format(club=tenant_name(tenant_id))


def _format_context(chunks: list[RetrievedChunk]) -> tuple[str, list[dict]]:
    """Formatea el contexto respetando un presupuesto de tokens (control de coste):
    añade chunks por orden de relevancia hasta agotar el presupuesto."""
    lines: list[str] = []
    citations: list[dict] = []
    budget = settings.context_token_budget
    used = 0
    for i, c in enumerate(chunks, start=1):
        cost = _est_tokens(c.content)
        if lines and used + cost > budget:   # garantiza al menos 1 chunk
            break
        used += cost
        tag = c.title or c.source_type
        lines.append(f"[{i}] ({tag}) {c.content}")
        citations.append({
            "n": i, "chunk_id": str(c.id), "title": c.title,
            "source_type": c.source_type, "source_url": c.source_url,
        })
    return "\n\n".join(lines), citations


def _trim(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + "…"


def _format_history(history: list[dict]) -> str:
    """Reinyecta el historial TRUNCANDO cada mensaje (no se reenvían respuestas
    largas enteras en cada turno: es lo que dispara el gasto de tokens, §6.4)."""
    if not history:
        return ""
    role_es = {"user": "Usuario", "assistant": "Asistente"}
    limit = settings.history_msg_char_limit
    turns = "\n".join(
        f"{role_es.get(m['role'], m['role'])}: {_trim(m['content'], limit)}"
        for m in history
    )
    return f"HISTORIAL DE LA CONVERSACIÓN (solo para contexto):\n{turns}\n\n"


def build_user_prompt(*, query: str, chunks: list[RetrievedChunk],
                      history: list[dict]) -> tuple[str, list[dict]]:
    """Construye el prompt de usuario y devuelve también las citas estructuradas."""
    context, citations = _format_context(chunks)
    history_block = _format_history(history)
    prompt = (
        f"{history_block}"
        f"CONTEXTO:\n{context}\n\n"
        f"PREGUNTA: {query}"
    )
    return prompt, citations
