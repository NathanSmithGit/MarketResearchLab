"""Language model providers behind one small interface.

- ``ollama``: a model running locally. Free and private; the default.
- ``openai``: any service with an OpenAI-compatible chat API (set MRL_LLM_URL and
  MRL_LLM_API_KEY).
"""

from __future__ import annotations

from typing import Protocol

import httpx

from mrl.config import Settings


class LLMError(RuntimeError):
    pass


class LLM(Protocol):
    name: str

    def chat(self, system: str, user: str) -> str: ...


class OllamaLLM:
    def __init__(self, model: str, url: str, timeout: float = 300, client: httpx.Client | None = None):
        self.name, self.model = f"ollama/{model}", model
        self.client = client or httpx.Client(base_url=url, timeout=timeout)

    def chat(self, system: str, user: str) -> str:
        body = {"model": self.model, "stream": False, "think": False,
                "messages": _messages(system, user),
                # Ollama's default context is too short for the passages and would
                # silently drop the start of the prompt.
                "options": {"temperature": 0, "num_ctx": 8192, "seed": 0}}
        data = _post(self.client, "/api/chat", body, f"Is Ollama running, and is {self.model} pulled?")
        # Reasoning models can put their thinking in the reply; only the answer is wanted.
        return data["message"]["content"].rpartition("</think>")[2]


class OpenAICompatibleLLM:
    def __init__(self, model: str, url: str, api_key: str, timeout: float = 120,
                 client: httpx.Client | None = None):
        self.name, self.model = f"api/{model}", model
        self.client = client or httpx.Client(
            base_url=url, timeout=timeout, headers={"Authorization": f"Bearer {api_key}"})

    def chat(self, system: str, user: str) -> str:
        body = {"model": self.model, "messages": _messages(system, user), "temperature": 0}
        data = _post(self.client, "chat/completions", body, "Check MRL_LLM_URL, model and key.")
        return data["choices"][0]["message"]["content"]


def _messages(system: str, user: str) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _post(client: httpx.Client, path: str, body: dict, hint: str) -> dict:
    try:
        resp = client.post(path, json=body)
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPStatusError as e:
        raise LLMError(f"The model returned HTTP {e.response.status_code}. {hint}") from e
    except httpx.HTTPError as e:
        raise LLMError(f"Could not reach the model ({type(e).__name__}). {hint}") from e


def make_llm(settings: Settings) -> LLM:
    if settings.llm_provider == "ollama":
        return OllamaLLM(settings.llm_model, settings.llm_url or "http://localhost:11434")
    if settings.llm_provider == "openai":
        if not settings.llm_url:
            raise LLMError("Set MRL_LLM_URL to the API's base URL, ending in a slash.")
        return OpenAICompatibleLLM(settings.llm_model, settings.llm_url, settings.llm_api_key)
    raise LLMError(f"Unknown MRL_LLM_PROVIDER {settings.llm_provider!r}: use 'ollama' or 'openai'.")
