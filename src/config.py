"""Configuración central del agente. Todo lo que cambia entre entornos vive acá."""
from pathlib import Path
import os

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW_XLSX = DATA / "raw" / "dataset_contracargos.xlsx"
DB_PATH = DATA / "ciri.db"
POLICIES_DIR = DATA / "politicas"
NEW_CASES = DATA / "casos_nuevos" / "casos_nuevos.json"
PROMPTS_DIR = ROOT / "prompts"
OUTPUT = ROOT / "output"

# --- Modelos -----------------------------------------------------------------
# Investigador + Resolutor: el modelo más capaz (razonamiento con tools).
# Triage: modelo chico y barato (es una clasificación).
# Juez: otro modelo distinto al que generó, para bajar el sesgo de auto-evaluación.
MODEL_AGENT = os.getenv("CIRI_MODEL_AGENT", "claude-opus-5-5")
MODEL_TRIAGE = os.getenv("CIRI_MODEL_TRIAGE", "claude-haiku-5-5")
MODEL_JUDGE = os.getenv("CIRI_MODEL_JUDGE", "claude-sonnet-5-5")

# USD por millón de tokens (input, output). Se usa para estimar costo por caso.
PRICING = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}

PROMPT_VERSION = os.getenv("CIRI_PROMPT_VERSION", "v2")

# --- Umbrales de negocio ------------------------------------------------------
HITL_CONFIDENCE = 0.75        # debajo de esto el caso va sí o sí a un analista
HITL_AMOUNT_USD = 3000        # montos altos siempre con revisión humana
JUDGE_MIN_SCORE = 3.5         # promedio mínimo (1-5) del LLM-as-a-Judge
MAX_AGENT_STEPS = 8           # tope de iteraciones del loop de tools
SEMANTIC_CACHE_THRESHOLD = 0.92

# Comercios fuera de LATAM (POL-EXC-004). En prod esto sale del maestro de comercios.
INTERNATIONAL_MERCHANTS = {
    "Amazon", "eBay", "AliExpress", "Netflix", "Spotify", "Steam",
    "Airbnb", "Booking", "Uber", "PayPal Store",
}


def use_llm() -> bool:
    """Si hay credenciales de Anthropic usamos Claude; si no, el modo offline determinístico."""
    if os.getenv("CIRI_OFFLINE") == "1":
        return False
    return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))
