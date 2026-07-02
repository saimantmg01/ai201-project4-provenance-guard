"""Central configuration for Provenance Guard."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = "llama-3.3-70b-versatile"

# Offline/dev mode: simulate the LLM signal instead of calling Groq.
MOCK_LLM = os.getenv("MOCK_LLM", "0") == "1"

BASE_DIR = Path(__file__).resolve().parent
# Override with DB_PATH env var if needed (e.g. tests, network filesystems).
DB_PATH = Path(os.getenv("DB_PATH", BASE_DIR / "data" / "provenance.db"))

# Signal weights (LLM is the richer signal).
LLM_WEIGHT = 0.6
STYLO_WEIGHT = 0.4

# If the two signals disagree by more than this, clamp into the uncertain band.
DISAGREEMENT_GAP = 0.4
UNCERTAIN_CLAMP = (0.40, 0.60)

# Attribution thresholds — deliberately asymmetric: accusing a human of using AI
# (false positive) is worse than missing AI content, so the AI band requires more
# evidence (0.75) than the human band (0.35).
AI_THRESHOLD = 0.75
HUMAN_THRESHOLD = 0.35

# Rate limits for POST /submit (see README for reasoning).
SUBMIT_RATE_LIMIT = "10 per minute;100 per day"
APPEAL_RATE_LIMIT = "5 per minute;20 per day"
