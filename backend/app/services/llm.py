"""Provider-agnostic LLM client with PII-masked logging & INR cost tracking.

Supports:
- Google Gemini REST API (`GEMINI_API_KEY`)
- OpenAI-compatible Chat Completions (`OPENAI_API_KEY`, works with OpenAI/Groq/OpenRouter/DeepSeek)
- Deterministic `rules` mode when no API key is configured (so tests & 300-case eval work offline)
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)

# Approximate per-1M-token USD pricing for cost-per-rescued-shipment accounting
_PRICING_USD_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.6-flash": (1.50, 7.50),
    "gemini-3.8-flash": (1.50, 7.50),
    "gemini-3.1-pro": (2.00, 12.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1-mini": (0.40, 1.60),
}


@dataclass
class LlmResult:
    data: dict[str, Any]
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_inr: float
    masked_prompt_preview: str


def estimate_cost_inr(model: str, prompt_tokens: int, completion_tokens: int, usd_to_inr: float) -> float:
    in_rate, out_rate = _PRICING_USD_PER_1M.get(model, (0.15, 0.60))
    usd = (prompt_tokens / 1_000_000.0) * in_rate + (completion_tokens / 1_000_000.0) * out_rate
    return round(usd * usd_to_inr, 6)


def resolve_provider(settings: Settings) -> str:
    pref = (settings.llm_provider or "auto").lower().strip()
    if pref == "gemini" and settings.gemini_api_key:
        return "gemini"
    if pref == "openai" and settings.openai_api_key:
        return "openai"
    if pref == "rules":
        return "rules"
    if pref == "auto":
        if settings.gemini_api_key:
            return "gemini"
        if settings.openai_api_key:
            return "openai"
    return "rules"


async def call_llm_json(
    *,
    settings: Settings,
    system_prompt: str,
    masked_user_prompt: str,
) -> LlmResult | None:
    """Call configured LLM expecting a JSON object response.

    IMPORTANT: Caller MUST pass PII-masked prompts only!
    Returns None if provider is 'rules' or call fails (so agent falls back gracefully).
    """
    provider = resolve_provider(settings)
    if provider == "rules":
        return None

    preview = f"SYS:{system_prompt[:200]} | USR:{masked_user_prompt[:500]}"

    try:
        if provider == "gemini":
            return await _call_gemini(settings, system_prompt, masked_user_prompt, preview)
        if provider == "openai":
            return await _call_openai(settings, system_prompt, masked_user_prompt, preview)
    except httpx.HTTPStatusError as exc:
        logger.warning(
            "LLM call (%s) failed with HTTP %d, falling back to deterministic parser",
            provider,
            exc.response.status_code,
        )
        return None
    except Exception as exc:
        logger.warning("LLM call (%s) failed, falling back to deterministic parser: %s", provider, type(exc).__name__)
        return None
    return None


async def _call_gemini(
    settings: Settings,
    system_prompt: str,
    masked_user_prompt: str,
    preview: str,
) -> LlmResult | None:
    model = settings.gemini_model
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": masked_user_prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(url, params={"key": settings.gemini_api_key}, json=payload)
        resp.raise_for_status()
        body = resp.json()

    text = body["candidates"][0]["content"]["parts"][0]["text"]
    usage = body.get("usageMetadata", {})
    pt = int(usage.get("promptTokenCount", 0))
    # Thinking tokens are billed at the output token rate on Gemini reasoning/thinking models.
    ct = int(usage.get("candidatesTokenCount", 0)) + int(usage.get("thoughtsTokenCount", 0))
    data = json.loads(text)
    if not isinstance(data, dict):
        return None
    return LlmResult(
        data=data,
        provider="gemini",
        model=model,
        prompt_tokens=pt,
        completion_tokens=ct,
        cost_inr=estimate_cost_inr(model, pt, ct, settings.usd_to_inr),
        masked_prompt_preview=preview,
    )


async def _call_openai(
    settings: Settings,
    system_prompt: str,
    masked_user_prompt: str,
    preview: str,
) -> LlmResult | None:
    base_url = settings.openai_base_url.rstrip("/")
    url = f"{base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.openai_api_key}",
        "Content-Type": "application/json",
    }
    models_to_try = [settings.openai_model]
    # On Groq free tier, each model has its own 10 RPM / 100 RPD quota.
    # Fail over once to openai/gpt-oss-20b on HTTP 429 to double burst headroom.
    if "api.groq.com" in base_url and settings.openai_model != "openai/gpt-oss-20b":
        models_to_try.append("openai/gpt-oss-20b")

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp: httpx.Response | None = None
        used_model = settings.openai_model
        for idx, model in enumerate(models_to_try):
            used_model = model
            payload = {
                "model": model,
                "temperature": 0.1,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": masked_user_prompt},
                ],
            }
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code == 429 and idx < len(models_to_try) - 1:
                logger.warning(
                    "LLM model %s hit HTTP 429; failing over to %s",
                    model,
                    models_to_try[idx + 1],
                )
                continue
            resp.raise_for_status()
            break

    assert resp is not None
    body = resp.json()
    text = body["choices"][0]["message"]["content"]
    usage = body.get("usage", {})
    pt = int(usage.get("prompt_tokens", 0))
    ct = int(usage.get("completion_tokens", 0))
    data = json.loads(text)
    if not isinstance(data, dict):
        return None
    return LlmResult(
        data=data,
        provider="openai",
        model=used_model,
        prompt_tokens=pt,
        completion_tokens=ct,
        cost_inr=estimate_cost_inr(used_model, pt, ct, settings.usd_to_inr),
        masked_prompt_preview=preview,
    )
