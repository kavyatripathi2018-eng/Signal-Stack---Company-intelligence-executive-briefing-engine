import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()
ROOT = Path(__file__).resolve().parent.parent
DB_URL = os.getenv("DATABASE_URL", f"sqlite:///{ROOT / 'signalstack.db'}")

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

CONTACT = os.getenv("CONTACT_EMAIL", "contact@example.com")
USER_AGENT = f"SignalStackBot/1.0 (research project; {CONTACT})"
CRAWL_DELAY_SECONDS = 2.0      # min gap between requests to the same domain
HTTP_TIMEOUT = 20
MAX_PAGE_CHARS = 12000          # per page sent to the LLM
