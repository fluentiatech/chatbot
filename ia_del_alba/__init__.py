"""IA del Alba — backend RAG (ingesta + consulta) sobre pgvector con Gemini."""
import asyncio
import sys

# En Windows, psycopg async requiere el SelectorEventLoop (el Proactor por
# defecto no es compatible). Se fija aquí, el primer módulo del paquete que se
# importa, para que aplique tanto en los scripts como bajo uvicorn.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# Usa el almacén de certificados del sistema operativo para TLS. Necesario en
# equipos con proxy/antivirus que interceptan HTTPS (su CA está en Windows pero
# no en el bundle de certifi). Mantiene la verificación activada.
try:
    import truststore

    truststore.inject_into_ssl()
except Exception:  # noqa: BLE001 — si no está instalado, se sigue con certifi
    pass

__version__ = "1.0.0"
