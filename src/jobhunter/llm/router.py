"""Unified Ollama + Cloud LLM Router with native Ollama structured JSON & multimodal vision support."""

from __future__ import annotations

import base64
import json
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

import httpx
from pydantic import BaseModel

if TYPE_CHECKING:
    from jobhunter.db.repository import Repository
    from jobhunter.llm.gemini_client import GeminiClient

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def _clean_json_text(raw_text: str) -> str:
    """Strip Qwen/reasoning `<think>...</think>` tags and markdown fences before JSON parsing."""
    cleaned = _THINK_BLOCK_RE.sub("", raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _parse_schema(raw_text: str, response_schema: type[T]) -> T:
    cleaned = _clean_json_text(raw_text)
    if not cleaned:
        raise RuntimeError("LLM returned empty content after cleaning.")
    try:
        return response_schema.model_validate_json(cleaned)
    except Exception:
        # Attempt to extract the first top-level JSON object if trailing text exists
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            return response_schema.model_validate(json.loads(cleaned[start : end + 1]))
        return response_schema.model_validate(json.loads(cleaned))


class LLMRouter:
    """Routes structured JSON & multimodal calls to local Ollama (qwen3.5:35b) and/or Gemini.

    Modes (`provider`):
    - `"ollama"` (default): 100% local Ollama via native `/api/chat` (strict JSON schema + vision).
      Never calls cloud Gemini.
    - `"hybrid"`: Tries local Ollama first, falls back to Gemini only on failure.
    - `"gemini"`: Uses Gemini API directly.
    """

    def __init__(
        self,
        *,
        gemini: GeminiClient | None = None,
        provider: str = "ollama",
        local_base_url: str = "http://host.docker.internal:11434",
        local_model: str = "qwen3.5:35b",
        local_api_key: str = "ollama",
        local_timeout_sec: float = 120.0,
        local_think: bool = False,
        repo: Repository | None = None,
        default_component: str = "general",
    ) -> None:
        self.gemini = gemini
        self.provider = (provider or "ollama").strip().lower()
        self.local_base_url = (local_base_url or "http://host.docker.internal:11434").strip().rstrip("/")
        self.local_model = (local_model or "qwen3.5:35b").strip()
        self.local_api_key = local_api_key or "ollama"
        self.local_timeout_sec = float(local_timeout_sec)
        self.local_think = bool(local_think)
        self.repo = repo
        self.default_component = default_component

    @property
    def _ollama_root_url(self) -> str:
        """Return Ollama server root (strips `/v1` and rewrites localhost -> host.docker.internal inside Docker)."""
        url = self.local_base_url.rstrip("/")
        if url.endswith("/v1"):
            url = url[:-3].rstrip("/")
        if Path("/.dockerenv").exists():
            url = re.sub(
                r"^(https?://)(127\.0\.0\.1|localhost)(?=[:/]|$)",
                r"\1host.docker.internal",
                url,
                flags=re.IGNORECASE,
            )
        return url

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

    def _call_ollama_native(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[T],
        image_bytes: bytes | None = None,
    ) -> T:
        """Call Ollama native `/api/chat` with grammar-enforced JSON schema and optional vision image."""
        schema_dict = response_schema.model_json_schema()
        user_msg: dict[str, Any] = {"role": "user", "content": prompt}
        if image_bytes:
            user_msg["images"] = [base64.b64encode(image_bytes).decode("ascii")]

        payload: dict[str, Any] = {
            "model": self.local_model,
            "stream": False,
            "think": self.local_think,
            "format": schema_dict,
            "options": {
                "temperature": 0.1,
            },
            "messages": [
                {"role": "system", "content": system_instruction},
                user_msg,
            ],
        }
        url = f"{self._ollama_root_url}/api/chat"
        with httpx.Client(timeout=self.local_timeout_sec) as client:
            resp = client.post(url, json=payload)
            if resp.status_code == 400 and "think" in (resp.text or "").lower():
                # Fallback for older Ollama versions that don't support top-level `think`
                payload.pop("think", None)
                resp = client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        raw_text = (data.get("message", {}).get("content", "") or "").strip()
        return _parse_schema(raw_text, response_schema)

    def _call_openai_compat(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[T],
    ) -> T:
        """Fallback for generic OpenAI-compatible local servers (LM Studio, vLLM, llama-server)."""
        schema_json = json.dumps(response_schema.model_json_schema(), ensure_ascii=False)
        full_system = (
            f"{system_instruction}\n\n"
            f"Respond ONLY with valid JSON matching this JSON Schema:\n{schema_json}"
        )
        base = self.local_base_url if self.local_base_url.endswith("/v1") else f"{self.local_base_url}/v1"
        url = f"{base}/chat/completions"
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
        return _parse_schema(raw_text, response_schema)

    def _call_local_with_retry(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[T],
        image_bytes: bytes | None = None,
    ) -> T:
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                return self._call_ollama_native(
                    system_instruction=system_instruction,
                    prompt=prompt,
                    response_schema=response_schema,
                    image_bytes=image_bytes,
                )
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                # If /api/chat returned 404 (not Ollama, e.g. vLLM/LM Studio), try /v1/chat/completions
                if exc.response.status_code == 404 and image_bytes is None:
                    return self._call_openai_compat(
                        system_instruction=system_instruction,
                        prompt=prompt,
                        response_schema=response_schema,
                    )
                logger.warning(
                    "Ollama call attempt %d failed (%s): %s", attempt + 1, self.local_model, exc
                )
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "Ollama call attempt %d failed (%s): %s", attempt + 1, self.local_model, exc
                )
        raise RuntimeError(
            f"Ollama request to {self._ollama_root_url} (model={self.local_model}) failed: {last_exc}. "
            "Verify Ollama is running and reachable (if using Docker, set OLLAMA_HOST=0.0.0.0 on the host)."
        ) from last_exc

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
        use_local = self.provider in {"ollama", "local", "hybrid"} and prefer_local and bool(self.local_base_url)

        if use_local:
            try:
                result = self._call_local_with_retry(
                    system_instruction=system_instruction,
                    prompt=prompt,
                    response_schema=response_schema,
                )
                self._log_usage(
                    component=comp,
                    provider="ollama",
                    model=self.local_model,
                    prompt_chars=prompt_chars,
                    response_chars=len(result.model_dump_json()),
                    saved_locally=True,
                )
                return result
            except Exception as exc:
                if self.provider in {"ollama", "local"} or self.gemini is None:
                    raise
                logger.warning(
                    "Local Ollama (%s) failed for %s (%s); falling back to Gemini.",
                    self.local_model,
                    comp,
                    exc,
                )

        if self.gemini is None:
            raise RuntimeError("No cloud Gemini client configured and local Ollama is disabled.")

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
        prompt_chars = len(system_instruction) + len(prompt)
        use_local = self.provider in {"ollama", "local", "hybrid"} and bool(self.local_base_url)

        if use_local:
            try:
                result = self._call_local_with_retry(
                    system_instruction=system_instruction,
                    prompt=prompt,
                    response_schema=response_schema,
                    image_bytes=image_bytes,
                )
                self._log_usage(
                    component="vision_som",
                    provider="ollama",
                    model=self.local_model,
                    prompt_chars=prompt_chars,
                    response_chars=len(result.model_dump_json()),
                    saved_locally=True,
                )
                return result
            except Exception as exc:
                if self.provider in {"ollama", "local"} or self.gemini is None:
                    raise
                logger.warning(
                    "Local Ollama vision (%s) failed (%s); falling back to Gemini.",
                    self.local_model,
                    exc,
                )

        if self.gemini is None:
            raise RuntimeError("Gemini client is not configured and local Ollama vision failed.")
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
            prompt_chars=prompt_chars,
            response_chars=len(result.model_dump_json()),
            saved_locally=False,
        )
        return result
