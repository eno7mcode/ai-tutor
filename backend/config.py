import os
from dotenv import load_dotenv

load_dotenv()

# --- Groq (free tier) -------------------------------------------------------
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()
GROQ_FALLBACK_MODEL = os.getenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b").strip()
GROQ_FAST_MODEL = os.getenv("GROQ_FAST_MODEL", "openai/gpt-oss-20b").strip()

# --- Anthropic Claude (paid, very cheap with Haiku) --------------------------
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-haiku-5-5").strip()
ANTHROPIC_FAST_MODEL = os.getenv("ANTHROPIC_FAST_MODEL", ANTHROPIC_MODEL).strip()
# USD per million tokens for the models above (Claude Haiku 5.5 list price). Update if you change model.
ANTHROPIC_PRICE_IN = float(os.getenv("ANTHROPIC_PRICE_IN", "0.10"))
ANTHROPIC_PRICE_OUT = float(os.getenv("ANTHROPIC_PRICE_OUT", "0.50"))
# Hard spending cap per calendar month. When reached, the app switches to Groq (free) automatically.
ANTHROPIC_MONTHLY_BUDGET_USD = float(os.getenv("ANTHROPIC_MONTHLY_BUDGET_USD", "5"))

# Order the app tries providers in. Default: Claude first when a key is set, Groq as free fallback.
# Default: Groq (free) first for everyday jobs, Claude only as a paid fallback.
# The lesson builder still asks Claude directly for the few parts where quality matters most.
AI_PROVIDERS = [p.strip().lower() for p in os.getenv("AI_PROVIDERS", "groq,anthropic").split(",") if p.strip()]

# Claude's job in each new lesson: "blueprint,intuition" (recommended), "blueprint" (cheapest),
# "all" (every section by Claude, most expensive) or "none" (Groq only, free).
CLAUDE_LESSON_PARTS = [p.strip().lower() for p in os.getenv("CLAUDE_LESSON_PARTS", "blueprint,intuition").split(",") if p.strip()]
# Hard Claude spending limit for ONE lesson (USD). After this, Groq writes everything left.
LESSON_CLAUDE_CAP_USD = float(os.getenv("LESSON_CLAUDE_CAP_USD", "0.01"))
# When Groq's free daily limit is used up, Claude writes the whole lesson instead (about 1-2 US cents each).
# This is the per-lesson ceiling in that case. The monthly budget above still applies.
LESSON_OVERFLOW_CAP_USD = float(os.getenv("LESSON_OVERFLOW_CAP_USD", "0.06"))

# How many lesson sections to write at the same time (1 = one after another).
# Claude handles 3 comfortably; Groq's free per-minute limit needs 1.
LESSON_PARALLEL = int(os.getenv("LESSON_PARALLEL", "3"))
# Days a generated lesson stays in the shared lesson library (instant for the next student).
LESSON_CACHE_DAYS = int(os.getenv("LESSON_CACHE_DAYS", "30"))

DATABASE_PATH = os.getenv("DATABASE_PATH", "study_tutor.db")
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "25"))
FRONTEND_ORIGIN = os.getenv("FRONTEND_ORIGIN", "http://localhost:5173")