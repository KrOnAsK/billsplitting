"""Translate receipt line items into a common language.

Three providers, picked with ZECHE_TRANSLATE_PROVIDER:

  none            leave everything as printed (default)
  libretranslate  a LibreTranslate container — self-contained, no API key
  ollama          any Ollama model, much better on menu items than plain MT
  openai          any OpenAI-compatible /v1/chat/completions endpoint

Whatever the provider, the original text is kept alongside the translation.
Nobody at the table can match "grilled pork belly" back to what's printed on
the paper unless the German is still there.
"""
from __future__ import annotations

import json
import os
import re

import httpx

PROVIDER = os.environ.get("ZECHE_TRANSLATE_PROVIDER", "none").lower().strip()
URL = os.environ.get("ZECHE_TRANSLATE_URL", "http://libretranslate:5000").rstrip("/")
MODEL = os.environ.get("ZECHE_TRANSLATE_MODEL", "qwen2.5:7b")
API_KEY = os.environ.get("ZECHE_TRANSLATE_KEY", "")
TARGET = os.environ.get("ZECHE_TRANSLATE_TARGET", "en")
TIMEOUT = float(os.environ.get("ZECHE_TRANSLATE_TIMEOUT", "45"))

PROMPT = (
    "You are translating line items from a restaurant receipt into {target}.\n"
    "Rules:\n"
    "- Translate dish and drink names into what a menu in {target} would call them.\n"
    "- Leave proper nouns alone: brand names, breweries, wine varieties, and dishes\n"
    "  that keep their name in {target} (Wiener Schnitzel, Cappuccino, Prosecco).\n"
    "- Keep sizes and quantities as printed (0,5 / 0.3l / Gross / Klein -> large / small).\n"
    "- Never explain, never add words that are not on the receipt.\n"
    "- If an entry is already in {target}, or you are unsure, repeat it unchanged.\n"
    'Reply with JSON only: {{"items": ["...", "..."]}} — same length, same order.'
)


def enabled() -> bool:
    return PROVIDER in {"libretranslate", "ollama", "openai"}


def describe() -> str:
    if not enabled():
        return "off"
    return f"{PROVIDER} → {TARGET}"


def translate(names: list[str], target: str = "") -> list[str]:
    """Return one translation per input. Falls back to the input on any failure."""
    target = target or TARGET
    if not names or not enabled():
        return list(names)
    try:
        if PROVIDER == "libretranslate":
            out = _libretranslate(names, target)
        elif PROVIDER == "ollama":
            out = _ollama(names, target)
        else:
            out = _openai(names, target)
    except Exception:
        return list(names)

    if len(out) != len(names):
        return list(names)
    return [_clean(new) or old for new, old in zip(out, names)]


def _clean(s: str) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip(" \t\"'.")
    return s[:80]


def _libretranslate(names: list[str], target: str) -> list[str]:
    payload = {"q": names, "source": "auto", "target": target, "format": "text"}
    if API_KEY:
        payload["api_key"] = API_KEY
    r = httpx.post(f"{URL}/translate", json=payload, timeout=TIMEOUT)
    r.raise_for_status()
    got = r.json()["translatedText"]
    return got if isinstance(got, list) else [got]


def _ollama(names: list[str], target: str) -> list[str]:
    r = httpx.post(
        f"{URL}/api/chat",
        json={
            "model": MODEL,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": PROMPT.format(target=target)},
                {"role": "user", "content": json.dumps({"items": names}, ensure_ascii=False)},
            ],
        },
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    return json.loads(r.json()["message"]["content"])["items"]


def _openai(names: list[str], target: str) -> list[str]:
    headers = {"Authorization": f"Bearer {API_KEY}"} if API_KEY else {}
    r = httpx.post(
        f"{URL}/v1/chat/completions",
        headers=headers,
        json={
            "model": MODEL,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": PROMPT.format(target=target)},
                {"role": "user", "content": json.dumps({"items": names}, ensure_ascii=False)},
            ],
        },
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    return json.loads(r.json()["choices"][0]["message"]["content"])["items"]
