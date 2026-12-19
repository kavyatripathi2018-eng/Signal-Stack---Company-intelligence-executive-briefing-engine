"""LLM wrapper: Groq (free tier) primary, Gemini (free tier) fallback.
Features: JSON mode, robust JSON extraction, retries with backoff, SQLite cache."""
import hashlib, json, re, time
import httpx
from core import config
from core.db import session
from db.models import LLMCache

# Models confirmed available on this Groq key (order = preference)
FALLBACK_GROQ_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]


class LLMError(Exception):
    pass


def _extract_json(text: str):
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"(\{.*\}|\[.*\])", text, re.DOTALL)
        if m:
            return json.loads(m.group(1))
        raise


_exhausted: dict[str, float] = {}   # model -> time its daily quota ran out (skip it for an hour)


def _groq(system, user, temperature, effort="low"):
    from groq import Groq, NotFoundError, BadRequestError, RateLimitError
    client = Groq(api_key=config.GROQ_API_KEY)
    models = [config.GROQ_MODEL] + [m for m in FALLBACK_GROQ_MODELS if m != config.GROQ_MODEL]
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    last = None
    for model in models:
        if time.time() - _exhausted.get(model, 0) < 3600:
            continue
        for json_mode in (True, False):
            try:
                kwargs = dict(model=model, messages=messages, temperature=temperature)
                if "gpt-oss" in model:   # hidden reasoning tokens count against the per-minute limit
                    kwargs["reasoning_effort"] = effort
                else:
                    # Free tier caps this model at 1,000 output tokens/minute; without max_tokens every
                    # request is refused. With the cap it can still answer small calls (clustering, scoring).
                    kwargs["max_tokens"] = 1000
                if json_mode:
                    kwargs["response_format"] = {"type": "json_object"}
                r = client.chat.completions.create(**kwargs)
                return r.choices[0].message.content
            except NotFoundError as e:      # retired / no access -> next model
                last = e
                break
            except RateLimitError as e:     # each Groq model has its own daily quota
                msg = str(e)
                if "per day" in msg or "TPD" in msg or "RPD" in msg:
                    print(f"[llm] {model}: daily quota reached, trying next model")
                    _exhausted[model] = time.time()
                    last = e
                    break
                if "too large" in msg.lower():   # request exceeds this model's per-minute cap: never fits
                    last = e
                    break
                raise
            except BadRequestError as e:    # JSON mode unsupported / request too large -> retry or next model
                last = e
                if "too large" in str(e).lower() or getattr(e, "status_code", 0) == 413:
                    break
                continue
    raise last if last else RuntimeError("No Groq model available")


def _gemini(system, user, temperature, effort="low"):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{config.GEMINI_MODEL}:generateContent"
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"temperature": temperature, "responseMimeType": "application/json",
                             "thinkingConfig": {"thinkingLevel": "low" if effort == "low" else "high"}},
    }
    r = httpx.post(url, json=body, timeout=60, headers={"x-goog-api-key": config.GEMINI_API_KEY})
    if r.status_code == 400 and "thinking" in r.text.lower():   # model without thinking control
        body["generationConfig"].pop("thinkingConfig")
        r = httpx.post(url, json=body, timeout=60, headers={"x-goog-api-key": config.GEMINI_API_KEY})
    if r.status_code != 200:     # never echo the URL/key; keep the API's own error message
        raise RuntimeError(f"Gemini HTTP {r.status_code}: {r.text[:300]}")
    return r.json()["candidates"][0]["content"]["parts"][0]["text"]


def chat_json(system: str, user: str, temperature: float = 0.2, use_cache: bool = True,
              effort: str = "low"):
    """Return parsed JSON from the LLM. Always instruct the model what JSON shape to return.
    effort: reasoning effort for reasoning models ("low" for routine extraction/scoring,
    "medium" for planning and the brief)."""
    system = system + "\nRespond ONLY with valid JSON."
    key = hashlib.sha256(f"{config.GROQ_MODEL}|{system}|{user}|{temperature}".encode()).hexdigest()
    if use_cache:
        with session() as s:
            hit = s.get(LLMCache, key)
            if hit:
                return json.loads(hit.response)

    providers = []
    if config.GROQ_API_KEY:
        providers.append(("groq", _groq))
    if config.GEMINI_API_KEY and not config.GEMINI_API_KEY.startswith(("optional", "your_")):
        providers.append(("gemini", _gemini))
    if not providers:
        raise LLMError("No LLM API key configured. Set GROQ_API_KEY in .env")

    last_err = None
    for pi, (name, fn) in enumerate(providers):
        has_next = pi < len(providers) - 1
        for attempt in range(3):
            try:
                data = _extract_json(fn(system, user, temperature, effort))
                if use_cache:
                    try:
                        with session() as s:
                            s.merge(LLMCache(key=key, response=json.dumps(data)))
                            s.commit()
                    except Exception as e:
                        print(f"[llm] cache write skipped: {str(e)[:120]}")
                return data
            except Exception as e:  # rate limit, bad JSON, network
                last_err = e
                msg = str(e)
                print(f"[llm] {name} attempt {attempt + 1} failed: {msg[:200]}")
                if any(x in msg for x in ("per day", "TPD", "RPD", "too large", "Request too large")):
                    break   # cannot succeed on this provider now -> try the next one immediately
                wait = 2 ** attempt * 2
                m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", msg)
                if m:      # free-tier per-minute limit: wait exactly as long as the API asks
                    wait = min(90, int(m.group(1) or 0) * 60 + float(m.group(2)) + 1)
                elif "429" in msg or "rate" in msg.lower():
                    wait = 20 * (attempt + 1)
                if has_next and wait > 5:
                    break   # don't sit out a rate limit when another free provider can answer now
                time.sleep(wait)
    raise LLMError(f"All LLM providers failed: {last_err}")