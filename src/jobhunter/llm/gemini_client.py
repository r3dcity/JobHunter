"""Cost-optimized Gemini API client using gemini-3.5-flash-lite with structured JSON outputs."""

from __future__ import annotations

import json
import logging
from typing import Any, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel
from tenacity import retry, stop_after_attempt, wait_exponential

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class GeminiClient:
    """Thin wrapper over google-genai defaulting to gemini-3.5-flash-lite (minimal thinking)."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        thinking_level: str = "minimal",
    ) -> None:
        if not api_key:
            raise ValueError("GEMINI_API_KEY is required to initialize GeminiClient.")
        self.client = genai.Client(api_key=api_key)
        self.model = model
        self.thinking_level = thinking_level

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[T],
    ) -> T:
        """Generate a schema-validated Pydantic object via Gemini structured outputs."""
        config_kwargs: dict[str, Any] = {
            "system_instruction": system_instruction,
            "response_mime_type": "application/json",
            "response_schema": response_schema,
        }
        try:
            config_kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_level=self.thinking_level
            )
        except Exception:
            # Fallback for SDK versions that expect thinking_budget instead of thinking_level
            pass

        try:
            response = self.client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(**config_kwargs),
            )
        except Exception as exc:
            if "thinking" in str(exc).lower() and "thinking_config" in config_kwargs:
                config_kwargs.pop("thinking_config", None)
                response = self.client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=types.GenerateContentConfig(**config_kwargs),
                )
            else:
                raise
        raw_text = (response.text or "").strip()
        if not raw_text:
            raise RuntimeError("Gemini returned an empty response.")

        try:
            return response_schema.model_validate_json(raw_text)
        except Exception:
            # Strip markdown fences if the model wrapped JSON unexpectedly
            cleaned = raw_text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            return response_schema.model_validate(json.loads(cleaned))

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    def generate_multimodal_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        response_schema: type[T],
    ) -> T:
        """Generate a schema-validated Pydantic object from text + screenshot image bytes."""
        image_part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type)
        contents: list[Any] = [prompt, image_part]

        config_kwargs: dict[str, Any] = {
            "system_instruction": system_instruction,
            "response_mime_type": "application/json",
            "response_schema": response_schema,
        }
        try:
            config_kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_level=self.thinking_level
            )
        except Exception:
            pass

        try:
            response = self.client.models.generate_content(
                model=self.model,
                contents=contents,
                config=types.GenerateContentConfig(**config_kwargs),
            )
        except Exception as exc:
            if "thinking" in str(exc).lower() and "thinking_config" in config_kwargs:
                config_kwargs.pop("thinking_config", None)
                response = self.client.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=types.GenerateContentConfig(**config_kwargs),
                )
            else:
                raise

        raw_text = (response.text or "").strip()
        if not raw_text:
            raise RuntimeError("Gemini multimodal returned an empty response.")

        try:
            return response_schema.model_validate_json(raw_text)
        except Exception:
            cleaned = raw_text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            return response_schema.model_validate(json.loads(cleaned))
