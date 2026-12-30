"""The models, behind one small interface so they can be swapped and compared.

Gemini runs in one of two ways:
    GEMINI_API_KEY set        Google AI Studio, which has a free tier
    GOOGLE_CLOUD_PROJECT set  Vertex AI, signed in with `gcloud auth application-default login`
The API key wins if both are set. Claude runs on Vertex AI only.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Protocol

from copilot.evidence import Evidence

GEMINI_MODEL = "gemini-3.8-flash"
CLAUDE_MODEL = "claude-haiku-5-5"
EMBEDDING_MODEL = "gemini-embedding-2"
EMBEDDING_SIZE = 768
# Thinking counts towards these. The first real Gemini report used 14,659, so 16,000 was too close.
GEMINI_MAX_OUTPUT_TOKENS = 32000
CLAUDE_MAX_OUTPUT_TOKENS = 16000     # the SDK wants streaming above about 21,000

# US dollars per million tokens (input, output), for estimates only. Checked 2026-12-30.
# Gemini: Vertex AI list price from January 1, 2027. Claude: Anthropic's own list price
# for prompts up to 100K tokens; Google sets its own price on Vertex AI.
PRICES = {GEMINI_MODEL: (1.50, 7.50), CLAUDE_MODEL: (0.10, 0.50)}


class LLMError(RuntimeError):
    """The model could not be reached or returned nothing usable."""


@dataclass
class LLMResult:
    data: dict
    input_tokens: int
    output_tokens: int           # includes thinking tokens, which are billed as output


class LLM(Protocol):
    model: str

    def generate(self, system: str, prompt: str, schema: dict) -> LLMResult: ...


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float | None:
    if model not in PRICES:
        return None
    price_in, price_out = PRICES[model]
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000


@contextmanager
def _clear_errors(model: str):
    """Turn sign-in, permission and network failures into one readable line."""
    import anthropic
    import httpx2
    from google.auth.exceptions import GoogleAuthError
    from google.genai.errors import APIError
    try:
        yield
    except GoogleAuthError as e:
        raise LLMError(f"Google sign-in failed. Run `gcloud auth application-default login`. ({e})") from e
    except (APIError, anthropic.APIError, httpx2.HTTPError) as e:
        raise LLMError(f"The call to {model} failed: {e}") from e


def _project_and_location() -> tuple[str, str]:
    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    if not project:
        raise LLMError(
            "GOOGLE_CLOUD_PROJECT is not set. Add it to .env and run "
            "`gcloud auth application-default login`, or use --dry-run to try this without a model."
        )
    return project, os.environ.get("GOOGLE_CLOUD_LOCATION") or "global"


def _parse(text: str | None, model: str) -> dict:
    try:
        data = json.loads(text or "")
    except json.JSONDecodeError as e:
        raise LLMError(f"{model} did not return valid JSON: {e}") from e
    if not isinstance(data, dict):
        raise LLMError(f"{model} returned JSON that is not an object")
    return data


def _genai_client():
    from google import genai
    # The free tier has low per-minute limits, so wait and try again when one is hit.
    retry = {"retry_options": {"attempts": 6, "initial_delay": 5, "max_delay": 60, "http_status_codes": [429, 503]}}
    if key := os.environ.get("GEMINI_API_KEY"):
        return genai.Client(vertexai=False, api_key=key, http_options=retry)
    if not os.environ.get("GOOGLE_CLOUD_PROJECT"):
        raise LLMError(
            "No Gemini access is set up. Add GEMINI_API_KEY to .env (free key: https://aistudio.google.com/apikey) "
            "or GOOGLE_CLOUD_PROJECT for Vertex AI. Use --dry-run to try this without a model."
        )
    project, location = _project_and_location()
    with _clear_errors("Vertex AI"):
        return genai.Client(vertexai=True, project=project, location=location, http_options=retry)


class Gemini:
    def __init__(self, model: str = GEMINI_MODEL, client=None):
        self.model = model
        self.client = client or _genai_client()

    def generate(self, system: str, prompt: str, schema: dict) -> LLMResult:
        with _clear_errors(self.model):
            response = self.client.models.generate_content(
                model=self.model,
                contents=prompt,
                config={
                    "system_instruction": system,
                    "response_mime_type": "application/json",
                    "response_json_schema": schema,
                    "max_output_tokens": GEMINI_MAX_OUTPUT_TOKENS,
                },
            )
        reason = response.candidates[0].finish_reason if response.candidates else "no answer"
        if getattr(reason, "value", reason) != "STOP":
            raise LLMError(f"{self.model} stopped early: {getattr(reason, 'value', reason)}")
        usage = response.usage_metadata
        return LLMResult(
            _parse(response.text, self.model),
            usage.prompt_token_count or 0,
            (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0),
        )


class Claude:
    def __init__(self, model: str = CLAUDE_MODEL, client=None):
        self.model = model
        if client is None:
            from anthropic import AnthropicVertex
            project, location = _project_and_location()
            client = AnthropicVertex(project_id=project, region=location)
        self.client = client

    def generate(self, system: str, prompt: str, schema: dict) -> LLMResult:
        with _clear_errors(self.model):
            response = self.client.messages.create(
                model=self.model,
                max_tokens=CLAUDE_MAX_OUTPUT_TOKENS,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
            )
        if response.stop_reason != "end_turn":
            raise LLMError(f"{self.model} stopped early: {response.stop_reason}")
        text = "".join(b.text for b in response.content if b.type == "text")
        return LLMResult(_parse(text, self.model), response.usage.input_tokens, response.usage.output_tokens)


class GeminiEmbedder:
    """gemini-embedding-2 takes the task as text in the prompt, not as a task_type setting."""

    name = f"{EMBEDDING_MODEL}:{EMBEDDING_SIZE}"

    def __init__(self, client=None):
        self.client = client or _genai_client()

    def _embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for start in range(0, len(texts), 50):
            # One Content per text. Plain strings would be merged into a single vector.
            batch = [{"role": "user", "parts": [{"text": t}]} for t in texts[start:start + 50]]
            with _clear_errors(EMBEDDING_MODEL):
                response = self.client.models.embed_content(
                    model=EMBEDDING_MODEL, contents=batch, config={"output_dimensionality": EMBEDDING_SIZE})
            if len(response.embeddings) != len(batch):
                raise LLMError(f"{EMBEDDING_MODEL} returned {len(response.embeddings)} vectors for {len(batch)} texts")
            out += [e.values for e in response.embeddings]
        return out

    def embed_documents(self, docs: list[Evidence]) -> list[list[float]]:
        return self._embed([f"title: {d.title} | text: {d.text}" for d in docs])

    def embed_query(self, question: str) -> list[float]:
        return self._embed([f"task: question answering | query: {question}"])[0]


def make_llm(name: str) -> LLM:
    return {"gemini": Gemini, "claude": Claude}[name]()
