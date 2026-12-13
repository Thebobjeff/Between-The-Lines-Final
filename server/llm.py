"""LLM providers. Pick one with BTL_LLM_PROVIDER:

  anthropic  Claude through the Anthropic API (needs ANTHROPIC_API_KEY)
  gemini     Google Gemini through its OpenAI-compatible endpoint (needs GEMINI_API_KEY)
  ollama     a model running on your own computer with Ollama (fully local, free)
  openai     any OpenAI-compatible server: LM Studio, llama.cpp server, vLLM, Jan…
  none       no AI at all: answers are built from the numbers (the default)

Every provider gets the same thing: a system prompt, a list of chat turns, and
optional images. Names never reach the model; the server only sends "You" and "Them".
"""
from __future__ import annotations

import base64
import os

import httpx

DEFAULT_MODELS = {"anthropic": "claude-sonnet-4-5", "gemini": "gemini-flash-latest", "ollama": "llama3.1", "openai": "local-model"}
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"


class LLM:
    def __init__(self, provider: str = "none", model: str | None = None, vision: bool | None = None,
                 base_url: str | None = None, api_key: str | None = None, timeout: float = 90):
        self.provider = provider
        self.model = model or DEFAULT_MODELS.get(provider, "")
        self.base_url = base_url
        self.api_key = api_key
        self.timeout = timeout
        self.vision = vision if vision is not None else provider in ("anthropic", "gemini")

    @property
    def enabled(self) -> bool:
        return self.provider in ("anthropic", "gemini", "ollama", "openai")

    def info(self) -> dict:
        label = {"anthropic": f"Claude ({self.model})", "gemini": f"Gemini ({self.model})", "ollama": f"{self.model} on Ollama (local)",
                 "openai": f"{self.model} (local server)"}.get(self.provider, "the numbers only (no AI)")
        return {"provider": self.provider, "model": self.model, "vision": self.enabled and self.vision, "label": label}

    async def chat(self, system: str, turns: list[dict], images: list[tuple[str, bytes]] | None = None,
                   max_tokens: int = 700) -> str | None:
        """turns: [{"role": "user"|"assistant", "content": str}], ending on a user turn."""
        if not self.enabled:
            return None
        images = images or []
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            if self.provider == "anthropic":
                msgs = [dict(t) for t in turns]
                if images:
                    blocks = [{"type": "image", "source": {"type": "base64", "media_type": mt,
                                                           "data": base64.b64encode(b).decode()}} for mt, b in images]
                    msgs[-1] = {"role": "user", "content": blocks + [{"type": "text", "text": msgs[-1]["content"]}]}
                r = await client.post(
                    (self.base_url or "https://api.anthropic.com") + "/v1/messages",
                    headers={"x-api-key": self.api_key or "", "anthropic-version": "2023-06-01"},
                    json={"model": self.model, "max_tokens": max_tokens, "system": system, "messages": msgs})
                r.raise_for_status()
                return "".join(b.get("text", "") for b in r.json().get("content", []))
            if self.provider == "ollama":
                msgs = [{"role": "system", "content": system}] + [dict(t) for t in turns]
                if images:
                    msgs[-1]["images"] = [base64.b64encode(b).decode() for _, b in images]
                r = await client.post((self.base_url or "http://localhost:11434") + "/api/chat",
                                      json={"model": self.model, "messages": msgs, "stream": False})
                r.raise_for_status()
                return r.json()["message"]["content"]
            # OpenAI-compatible (also Gemini, which serves the same API at its own address)
            msgs = [{"role": "system", "content": system}] + [dict(t) for t in turns]
            if images:
                parts = [{"type": "image_url", "image_url": {"url": f"data:{mt};base64,{base64.b64encode(b).decode()}"}}
                         for mt, b in images]
                msgs[-1] = {"role": "user", "content": [{"type": "text", "text": msgs[-1]["content"]}] + parts}
            url = (self.base_url or GEMINI_URL) + "/chat/completions" if self.provider == "gemini" \
                else (self.base_url or "http://localhost:1234") + "/v1/chat/completions"
            r = await client.post(url,
                                  headers={"Authorization": f"Bearer {self.api_key or 'local'}"},
                                  json={"model": self.model, "messages": msgs, "max_tokens": max_tokens})
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]


def llm_from_env() -> LLM:
    provider = os.environ.get("BTL_LLM_PROVIDER", "none").lower()
    vision = os.environ.get("BTL_VISION")
    return LLM(provider=provider, model=os.environ.get("BTL_MODEL") or None,
               vision=None if vision is None else vision.lower() in ("1", "true", "yes"),
               base_url=os.environ.get("BTL_LLM_URL") or None,
               api_key={"anthropic": os.environ.get("ANTHROPIC_API_KEY"), "gemini": os.environ.get("GEMINI_API_KEY")}.get(
                   provider, os.environ.get("BTL_LLM_KEY")))
