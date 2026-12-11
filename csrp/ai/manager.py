"""Tries every configured free AI provider in order and skips ones that are rate-limited or failing.

Configure providers with keys in .env (GROQ_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY ...). With no keys the bot
still works: dispatch uses its local language understanding and the roast channel uses built-in lines.
"""
from __future__ import annotations

import logging
import time
from typing import Optional

import aiohttp

from .base import AIResponse, ProviderError
from .openai_compat import OpenAICompatProvider

log = logging.getLogger(__name__)


class AIUnavailable(Exception):
    pass


class AIManager:
    def __init__(self, providers: list[dict], session_factory):
        self.providers = [
            OpenAICompatProvider(p["base_url"], p["key"], p["model"], session_factory, name=p["name"], label=p["name"].title(),
                                 needs_key=p["name"] != "ollama")
            for p in providers
        ]
        self.cooldown: dict[str, float] = {}
        self.last: Optional[AIResponse] = None

    @property
    def enabled(self) -> bool:
        return bool(self.providers)

    def status(self) -> list[tuple[str, str, str]]:
        now = time.time()
        out = []
        for p in self.providers:
            until = self.cooldown.get(p.name, 0)
            out.append((p.name, p.default_model, "cooling down" if until > now else "ready"))
        return out

    async def generate(self, *, system: str, prompt: str, max_tokens: int = 300, temperature: float = 0.7,
                       timeout: float = 15.0, json_mode: bool = False) -> AIResponse:
        errors = []
        now = time.time()
        for p in self.providers:
            if self.cooldown.get(p.name, 0) > now:
                continue
            try:
                resp = await p.generate(system=system, prompt=prompt, max_tokens=max_tokens, temperature=temperature,
                                        timeout=timeout, json_mode=json_mode)
                self.last = resp
                return resp
            except ProviderError as e:
                wait = e.retry_after or (600 if e.kind in {"auth", "model"} else 60)
                self.cooldown[p.name] = time.time() + wait
                errors.append(f"{p.name}: {e}")
                log.warning("AI provider %s failed (%s); cooling down %ss", p.name, e, int(wait))
            except (aiohttp.ClientError, TimeoutError) as e:
                self.cooldown[p.name] = time.time() + 60
                errors.append(f"{p.name}: {e.__class__.__name__} {e}".strip())
                log.warning("AI provider %s network error: %r", p.name, e)
        raise AIUnavailable("; ".join(errors) or "No AI provider configured")
