"""Konfiguracja ze zmiennych środowiskowych. Jedyne miejsce, które czyta os.environ."""
import hashlib
import logging
import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("kopernik")


def _int(name: str, default: int) -> int:
    return int(os.getenv(name) or default)


def _list(name: str, default: str) -> list[str]:
    return [x.strip() for x in (os.getenv(name) or default).split(",") if x.strip()]


# --- Klucze zewnętrznych usług (brak klucza = sekcja oznaczona jako niedostępna) ---
GEMINI_KEY = os.getenv("GEMINI_KEY", "")
GPT_KEY = os.getenv("GPT_KEY", "")
PERPLEXITY_KEY = os.getenv("PERPLEXITY_KEY", "")
FIRECRAWL_KEY = os.getenv("FIRECRAWL_KEY", "")  # tylko awaryjnie: strony z JS lub blokujące pobieranie
PAGESPEED_KEY = os.getenv("PAGESPEED_KEY", "")
SENUTO_BEARER_TOKEN = os.getenv("SENUTO_BEARER_TOKEN", "")
SENUTO_EMAIL = os.getenv("SENUTO_EMAIL", "")
SENUTO_PASSWORD = os.getenv("SENUTO_PASSWORD", "")
SENUTO_COUNTRY_ID = os.getenv("SENUTO_COUNTRY_ID", "200")
CRAWLER_UA = os.getenv("CRAWLER_UA", "Mozilla/5.0 (compatible; SiteAuditBot/3.0)")

# --- Modele: pierwszy działający wygrywa ---
GEMINI_MODELS = list(dict.fromkeys(
    _list("GEMINI_MODEL", "gemini-3.6-flash") + _list("GEMINI_FALLBACK_MODELS", "gemini-3.5-flash-lite")))
# Modele *-search-preview zostały wyłączone przez OpenAI 2026-07-23. Jeśli zostały w starej
# konfiguracji, pomijamy je: wyszukiwanie włącza dziś narzędzie `web_search`, a nie nazwa modelu.
GPT_MODELS = [m for m in dict.fromkeys(
    _list("GPT_MODEL", "gpt-6.3-astra") + _list("GPT_FALLBACK_MODELS", "gpt-4o")) if "search" not in m] or ["gpt-4o"]
PERPLEXITY_MODEL = os.getenv("PERPLEXITY_MODEL", "sonar")

# --- Bezpieczniki kosztowe ---
MAX_PAGES = _int("MAX_PAGES", 8)                        # ile podstron oceniamy w jednym audycie
MAX_FETCHES = _int("MAX_FETCHES", 16)                   # ile podstron wolno pobrać, żeby je znaleźć
MAX_RENDERS = _int("MAX_RENDERS", 3)                    # ile razy wolno użyć płatnego Firecrawl
MAX_PAGE_CHARS = _int("MAX_PAGE_CHARS", 9000)           # ile tekstu podstrony widzi model
REPORT_TTL_DAYS = _int("REPORT_TTL_DAYS", 7)            # tak długo domena dostaje raport z pamięci
AUDITS_PER_IP_DAY = _int("AUDITS_PER_IP_DAY", 5)
AUDITS_PER_DAY = _int("AUDITS_PER_DAY", 150)
LEADS_PER_IP_DAY = _int("LEADS_PER_IP_DAY", 10)
AUDIT_MAX_CONCURRENT = _int("AUDIT_MAX_CONCURRENT", 4)
AUDIT_MAX_QUEUE = _int("AUDIT_MAX_QUEUE", 12)           # publiczne zadania w toku i w kolejce

# --- Przechowywanie, leady, dostęp ---
FIRESTORE_PROJECT = os.getenv("FIRESTORE_PROJECT", "")
LEADS_TOKEN = os.getenv("LEADS_TOKEN", "")
PRO_TOKEN = os.getenv("PRO_TOKEN", "")
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASS = os.getenv("SMTP_PASS", "")
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = _int("SMTP_PORT", 587)
LEADS_EMAIL = os.getenv("LEADS_EMAIL", "") or SMTP_USER
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "https://strategiczni.ai/llms-audit").rstrip("/")
BRAND_LOGO_URL = os.getenv(
    "BRAND_LOGO_URL",
    "https://strategiczni.pl/wp-content/uploads/2026/01/ai-llm-ready-baner-1-e1769683544267.png")
BRAND_SITE_URL = os.getenv("BRAND_SITE_URL", "https://strategiczni.pl")
CLUTCH_PROFILE_URL = os.getenv("CLUTCH_PROFILE_URL", "https://clutch.co/profile/strategicznipl#summary")

# Podpisuje linki odblokowujące raport. Bez UNLOCK_SECRET wyprowadzamy go z istniejącego
# sekretu, żeby linki z maili przeżywały restart instancji.
UNLOCK_SECRET = os.getenv("UNLOCK_SECRET", "") or hashlib.sha256(
    f"kopernik-unlock:{LEADS_TOKEN or GEMINI_KEY or 'dev'}".encode()).hexdigest()

API_SCHEMA_VERSION = "1.0"
SCORING_VERSION = "2026-12.2"
