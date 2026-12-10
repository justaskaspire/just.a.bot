"""Lightweight multi-provider AI manager for just.a.bot.

Uses aiohttp only; provider requests run remotely, so no local model/GPU is needed.
Conversation history is in-memory, isolated by Telegram chat, and cleared on restart.
"""
import asyncio
import os
import time

import aiohttp


SYSTEM_PROMPT = (
    "You are JustaBot AI, a helpful and accurate assistant. "
    "Answer clearly and naturally, using the language of the user's message. "
    "Be concise unless detail is useful. Never invent facts; state uncertainty."
)
TIMEOUT = aiohttp.ClientTimeout(total=90, connect=15)
MAX_HISTORY_MESSAGES = 6
MAX_OUTPUT_TOKENS = int(os.getenv("AI_MAX_OUTPUT_TOKENS", "900"))
MAX_INPUT_CHARS = int(os.getenv("AI_MAX_INPUT_CHARS", "12000"))
COOLDOWN_DEFAULT = 60
MAX_COOLDOWN = 3600

# Provider-specific state is intentionally in RAM only.
_HISTORY = {}
_STATS = {}
_COOLDOWNS = {}
_SEMAPHORE = asyncio.Semaphore(2)


def _env(name, default=""):
    return os.getenv(name, default).strip()


def _provider_configs():
    account = _env("CLOUDFLARE_ACCOUNT_ID")
    cf_token = _env("CLOUDFLARE_API_TOKEN")
    providers = {
        "groq": {
            "key": _env("GROQ_API_KEY"),
            "url": "https://api.groq.com/openai/v1/chat/completions",
            "model": _env("GROQ_MODEL", "openai/gpt-oss-20b"),
            "kind": "openai",
        },
        "gemini": {
            "key": _env("GEMINI_API_KEY"),
            "url": "",
            "model": _env("GEMINI_MODEL", "gemini-3.5-flash-lite"),
            "kind": "gemini",
        },
        "cloudflare": {
            "key": cf_token if account else "",
            "url": f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1/chat/completions" if account else "",
            "model": _env("CLOUDFLARE_MODEL", "@cf/meta/llama-3.1-8b-instruct"),
            "kind": "openai",
        },
        "sambanova": {
            "key": _env("SAMBANOVA_API_KEY"),
            "url": _env("SAMBANOVA_BASE_URL", "https://api.sambanova.ai/v1") + "/chat/completions",
            "model": _env("SAMBANOVA_MODEL", "Meta-Llama-3.3-70B-Instruct"),
            "kind": "openai",
        },
        "openrouter": {
            "key": _env("OPENROUTER_API_KEY"),
            "url": "https://openrouter.ai/api/v1/chat/completions",
            "model": _env("OPENROUTER_MODEL", "openrouter/free"),
            "kind": "openai",
        },
    }
    return providers


def _order():
    raw = _env("AI_PROVIDER_ORDER", "groq,gemini,cloudflare,sambanova,openrouter")
    return [name.strip().lower() for name in raw.split(",") if name.strip()]


def _stat(name):
    return _STATS.setdefault(name, {"requests": 0, "success": 0, "errors": 0, "last_error": ""})


def _history_for(chat_id):
    return _HISTORY.setdefault(str(chat_id), [])


def reset_history(chat_id):
    _HISTORY.pop(str(chat_id), None)


def status_text():
    providers = _provider_configs()
    lines = ["🤖 <b>JUST.A.BOT AI MANAGER</b>", ""]
    for name in _order():
        cfg = providers.get(name)
        if not cfg:
            continue
        enabled = bool(cfg["key"] and cfg["url"] if name != "gemini" else cfg["key"])
        stat = _stat(name)
        cooldown = max(0, int(_COOLDOWNS.get(name, 0) - time.time()))
        state = "READY" if enabled and not cooldown else (f"COOLDOWN {cooldown}s" if enabled else "NOT CONFIGURED")
        lines.append(
            f"• <b>{name.title()}</b>: {state} | "
            f"{stat['success']} ok / {stat['errors']} errors"
        )
        if stat["last_error"]:
            lines.append(f"  Last error: {stat['last_error'][:100]}")
    lines.extend(["", f"Conversation chats in RAM: {len(_HISTORY)}",
                  f"History: last {MAX_HISTORY_MESSAGES} messages per chat",
                  "Fallback: enabled"])
    return "\n".join(lines)


def _headers(name, key):
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if name == "openrouter":
        headers["HTTP-Referer"] = "https://github.com/justaskaspire/just.a.bot"
        headers["X-Title"] = "just.a.bot"
    return headers


def _gemini_payload(messages):
    system = next((m["content"] for m in messages if m["role"] == "system"), SYSTEM_PROMPT)
    contents = []
    for item in messages:
        if item["role"] == "system":
            continue
        contents.append({
            "role": "model" if item["role"] == "assistant" else "user",
            "parts": [{"text": item["content"]}],
        })
    return {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": contents,
        "generationConfig": {"maxOutputTokens": MAX_OUTPUT_TOKENS},
    }


async def _call_provider(session, name, cfg, messages):
    if cfg["kind"] == "gemini":
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{cfg['model']}:generateContent?key={cfg['key']}"
        )
        async with session.post(url, json=_gemini_payload(messages)) as response:
            data = await response.json(content_type=None)
            if response.status >= 400:
                detail = (data.get("error") or {}).get("message", "Gemini request failed")
                raise ProviderError(response.status, str(detail)[:300], response.headers)
            candidates = data.get("candidates") or []
            parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
            answer = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
            if not answer:
                raise ProviderError(502, "Gemini returned an empty response", response.headers)
            return answer, data.get("usageMetadata") or {}

    payload = {
        "model": cfg["model"],
        "messages": messages,
        "max_tokens": MAX_OUTPUT_TOKENS,
        "stream": False,
    }
    async with session.post(cfg["url"], headers=_headers(name, cfg["key"]), json=payload) as response:
        data = await response.json(content_type=None)
        if response.status >= 400:
            detail = data.get("error", {})
            if isinstance(detail, dict):
                detail = detail.get("message") or detail.get("code") or str(detail)
            raise ProviderError(response.status, str(detail)[:300], response.headers)
        choices = data.get("choices") or []
        answer = ((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
        if not answer:
            raise ProviderError(502, "Provider returned an empty response", response.headers)
        return answer, data.get("usage") or {}


class ProviderError(Exception):
    def __init__(self, status, message, headers=None):
        super().__init__(message)
        self.status = status
        self.headers = headers or {}


def _cooldown_seconds(exc):
    if exc.status == 429:
        try:
            return min(MAX_COOLDOWN, max(15, int(float(exc.headers.get("Retry-After", 60)))))
        except (TypeError, ValueError):
            return 60
    if exc.status >= 500 or exc.status in (408, 425):
        return 45
    if exc.status in (401, 403):
        return 300
    return 0


async def generate(chat_id, prompt):
    """Generate a text answer with ordered provider fallback.

    History is committed only after a successful response, so failed attempts
    never poison the next turn.
    """
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("Please provide a question.")
    if len(prompt) > MAX_INPUT_CHARS:
        raise ValueError(f"Message is too long (maximum {MAX_INPUT_CHARS} characters).")

    configs = _provider_configs()
    history = list(_history_for(chat_id))
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(history[-MAX_HISTORY_MESSAGES:])
    messages.append({"role": "user", "content": prompt})

    attempted = []
    configured = []
    async with _SEMAPHORE:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            for name in _order():
                cfg = configs.get(name)
                if not cfg or not cfg["key"] or (name != "gemini" and not cfg["url"]):
                    continue
                configured.append(name)
                if _COOLDOWNS.get(name, 0) > time.time():
                    continue
                stat = _stat(name)
                stat["requests"] += 1
                attempted.append(name)
                try:
                    answer, usage = await _call_provider(session, name, cfg, messages)
                    stat["success"] += 1
                    stat["last_error"] = ""
                    new_history = history + [
                        {"role": "user", "content": prompt},
                        {"role": "assistant", "content": answer},
                    ]
                    _HISTORY[str(chat_id)] = new_history[-MAX_HISTORY_MESSAGES:]
                    return {
                        "text": answer,
                        "provider": name,
                        "model": cfg["model"],
                        "usage": usage,
                        "attempted": attempted,
                    }
                except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                    stat["errors"] += 1
                    stat["last_error"] = type(exc).__name__
                    _COOLDOWNS[name] = time.time() + 30
                except ProviderError as exc:
                    stat["errors"] += 1
                    stat["last_error"] = f"HTTP {exc.status}: {str(exc)[:120]}"
                    cooldown = _cooldown_seconds(exc)
                    if cooldown:
                        _COOLDOWNS[name] = time.time() + cooldown
                    # Model IDs and feature support differ by provider. Treat
                    # provider-specific client errors as a provider failure and
                    # continue to the next configured adapter.
                    if exc.status in (400, 404, 422):
                        _COOLDOWNS[name] = time.time() + 300
                except Exception as exc:
                    stat["errors"] += 1
                    stat["last_error"] = type(exc).__name__
                    _COOLDOWNS[name] = time.time() + 30

    if not configured:
        raise RuntimeError("No AI provider is configured. Add at least one API key to the hosting environment.")
    if not attempted:
        raise RuntimeError("All configured AI providers are in cooldown. Try again after their rate limits reset.")
    raise RuntimeError("All configured AI providers are unavailable or rate-limited. Tried: " + ", ".join(attempted))
