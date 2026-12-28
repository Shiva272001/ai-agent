"""Thin wrapper around the Google Gemini API (the only external API used)."""
import logging
import re
import time

from config import Config

log = logging.getLogger(__name__)


class LLMError(Exception):
    pass


def extract_json(text: str) -> str:
    """Strip markdown fences / chatter around a JSON object."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise LLMError("No JSON object in model response")
    return text[start:end + 1]


class GeminiClient:
    def __init__(self, api_key=None, model=None):
        self.api_key = Config.GEMINI_API_KEY if api_key is None else api_key
        self.model = model or Config.GEMINI_MODEL
        self._client = None

    @property
    def available(self) -> bool:
        key = (self.api_key or "").strip()
        return bool(key) and not key.startswith("your-")

    def generate(self, prompt: str, system: str = None, json_mode: bool = False, retries: int = 2) -> str:
        if not self.available:
            raise LLMError("GEMINI_API_KEY is not configured")
        from google import genai
        from google.genai import types

        if self._client is None:
            self._client = genai.Client(api_key=self.api_key, http_options=types.HttpOptions(timeout=25_000))
        cfg = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0.2,
            response_mime_type="application/json" if json_mode else "text/plain",
        )
        last = None
        for attempt in range(retries + 1):
            try:
                resp = self._client.models.generate_content(model=self.model, contents=prompt, config=cfg)
                if not resp.text:
                    raise LLMError("Empty response from Gemini")
                return resp.text
            except Exception as e:  # network, quota, bad model name...
                last = e
                log.warning("Gemini call failed (attempt %s): %s", attempt + 1, e)
                msg = str(e)
                if any(code in msg for code in ("400", "401", "403", "404", "NOT_FOUND", "API_KEY")):
                    break
                if attempt < retries:
                    time.sleep(1.5 * (attempt + 1))
        raise LLMError(f"Gemini request failed: {last}")
