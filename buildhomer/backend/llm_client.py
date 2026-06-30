import os
import json
import httpx
from typing import Optional, Any
from dotenv import load_dotenv

load_dotenv()

REPLIT_LLM_API_KEY = os.getenv("REPLIT_LLM_API_KEY", "")
REPLIT_LLM_URL = "https://replit.com/ai/v1/chat/completions"

FALLBACK_PROVIDER = os.getenv("LLM_FALLBACK_PROVIDER", "replit")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = os.getenv("GROQ_MODEL", "mixtral-8x7b-32768")


async def _call_replit(messages: list[dict], max_tokens: int = 512) -> str:
    headers = {
        "Authorization": f"Bearer {REPLIT_LLM_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "messages": messages,
        "max_tokens": max_tokens,
    }
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(REPLIT_LLM_URL, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]


async def _call_groq(messages: list[dict], max_tokens: int = 512) -> str:
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": GROQ_MODEL,
        "messages": messages,
        "max_tokens": max_tokens,
    }
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(GROQ_URL, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]


async def llm_complete(
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = 512,
    parse_json: bool = False,
    provider: Optional[str] = None,
) -> Any:
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    active_provider = provider or FALLBACK_PROVIDER

    try:
        if active_provider == "groq" and GROQ_API_KEY:
            raw = await _call_groq(messages, max_tokens)
        else:
            raw = await _call_replit(messages, max_tokens)
    except Exception as primary_err:
        try:
            if active_provider != "groq" and GROQ_API_KEY:
                raw = await _call_groq(messages, max_tokens)
            else:
                raise primary_err
        except Exception:
            raise primary_err

    if parse_json:
        start = raw.find("{")
        end = raw.rfind("}") + 1
        if start != -1 and end > start:
            return json.loads(raw[start:end])
        start = raw.find("[")
        end = raw.rfind("]") + 1
        if start != -1 and end > start:
            return json.loads(raw[start:end])
        raise ValueError(f"LLM did not return parseable JSON: {raw}")

    return raw


async def llm_structured(
    system_prompt: str,
    user_prompt: str,
    output_schema: dict,
    max_tokens: int = 512,
) -> dict:
    schema_hint = json.dumps(output_schema, indent=2)
    augmented_system = (
        f"{system_prompt}\n\n"
        f"You MUST respond with valid JSON matching this schema:\n{schema_hint}\n"
        "No markdown fences, no explanation — raw JSON only."
    )
    return await llm_complete(
        system_prompt=augmented_system,
        user_prompt=user_prompt,
        max_tokens=max_tokens,
        parse_json=True,
    )
