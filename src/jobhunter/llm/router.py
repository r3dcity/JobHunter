"""Unified Local + Cloud LLM Router with structured JSON validation and usage ledger tracking."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, TypeVar

import httpx
from pydantic import BaseModel

if TYPE_CHECKING:
    from jobhunter.db.repository import Repository
    from jobhunter.llm.gemini_client import GeminiClient

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class LLMRouter:
    """Routes structured JSON calls to an optional local OpenAI-compatible LLM first, then Gemini."""

    def __init__(
        self,
        *,
        gemini: GeminiClient | None,
        local_base_url: str = "",
        local_model: str = "qwen2.5:3b",
        local_api_key: str = "ollama",
        local_timeout_sec: float = 25.0,
        repo: Repository | None = None,
        default_component: str = "general",
    ) -> None:
        self.gemini = gemini
        self.local_base_url = (local_base_url or "").strip().rstrip("/")
        self.local_model = (local_model or "qwen2.5:3b").strip()
        self.local_api_key = local_api_key or "ollama"
        self.local_timeout_sec = local_timeout_sec
        self.repo = repo
        self.default_component = default_component

    def _log_usage(
        self,
        *,
        component: str,
        provider: str,
        model: str,
        prompt_chars: int,
        response_chars: int,
        saved_locally: bool,
    ) -> None:
        if self.repo is None:
            return
        try:
            self.repo.record_llm_usage(
                component=component,
                provider=provider,
                model=model,
                prompt_chars=prompt_chars,
                response_chars=response_chars,
                saved_locally=saved_locally,
            )
        except Exception:
            pass

    def _call_local_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[T],
    ) -> T:
        schema_json = json.dumps(response_schema.model_json_schema(), ensure_ascii=False)
        full_system = (
            f"{system_instruction}\n\n"
            f"Respond ONLY with valid JSON matching this JSON Schema:\n{schema_json}"
        )
        url = f"{self.local_base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": self.local_model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": full_system},
                {"role": "user", "content": prompt},
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.local_api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=self.local_timeout_sec) as client:
            resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        raw_text = (
            data.get("choices", [{}])[0].get("message", {}).get("content", "") or ""
        ).strip()
        if not raw_text:
            raise RuntimeError("Local LLM returned empty content.")

        try:
            return response_schema.model_validate_json(raw_text)
        except Exception:
            cleaned = (
                raw_text.removeprefix("```json")
                .removeprefix("```")
                .removesuffix("```")
                .strip()
            )
            return response_schema.model_validate(json.loads(cleaned))

    def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[T],
        component: str | None = None,
        prefer_local: bool = True,
    ) -> T:
        comp = component or self.default_component
        prompt_chars = len(system_instruction) + len(prompt)

        if prefer_local and self.local_base_url:
            try:
                result = self._call_local_json(
                    system_instruction=system_instruction,
                    prompt=prompt,
                    response_schema=response_schema,
                )
                self._log_usage(
                    component=comp,
                    provider="local_llm",
                    model=self.local_model,
                    prompt_chars=prompt_chars,
                    response_chars=len(result.model_dump_json()),
                    saved_locally=True,
                )
                return result
            except Exception as exc:
                logger.debug(
                    "Local LLM (%s) failed for %s (%s); falling back to Gemini.",
                    self.local_model,
                    comp,
                    exc,
                )

        if self.gemini is None:
            raise RuntimeError("No cloud Gemini client configured and local LLM unavailable.")

        result = self.gemini.generate_json(
            system_instruction=system_instruction,
            prompt=prompt,
            response_schema=response_schema,
        )
        self._log_usage(
            component=comp,
            provider="gemini",
            model=self.gemini.model,
            prompt_chars=prompt_chars,
            response_chars=len(result.model_dump_json()),
            saved_locally=False,
        )
        return result

    def generate_multimodal_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        response_schema: type[T],
    ) -> T:
        if self.gemini is None:
            raise RuntimeError("Gemini client is required for multimodal Vision SoM fallback.")
        result = self.gemini.generate_multimodal_json(
            system_instruction=system_instruction,
            prompt=prompt,
            image_bytes=image_bytes,
            mime_type=mime_type,
            response_schema=response_schema,
        )
        self._log_usage(
            component="vision_som",
            provider="gemini",
            model=self.gemini.model,
            prompt_chars=len(system_instruction) + len(prompt),
            response_chars=len(result.model_dump_json()),
            saved_locally=False,
        )
        return result
