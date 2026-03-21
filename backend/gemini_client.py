"""
gemini_client.py — Google Gemini API wrapper (Fixed)

ROOT CAUSE OF ORIGINAL ERROR:
  The old SDK (google-generativeai==0.7.x) does NOT support gemini-2.5-flash.
  That model requires the NEW SDK: google-genai>=1.0.0

  The old SDK silently failed or raised an opaque exception that was swallowed
  by rag_engine.py's broad except → returning the generic error message.

WHAT THIS FILE DOES:
  - Uses the new google-genai SDK (google.genai)
  - Supports ALL current Gemini models (1.5-flash, 2.0-flash, 2.5-flash, etc.)
  - Runs Gemini calls in a thread executor (SDK is synchronous, FastAPI is async)
  - Surfaces real errors with full messages so they're visible in logs
  - Falls back gracefully on transient errors (rate limits, timeouts)

Install: pip install google-genai>=1.0.0
"""
import os
import json
import asyncio
import logging
import re
from typing import Optional
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)


def _load_client():
    """Import and configure the new google-genai SDK client."""
    try:
        from google import genai
        from google.genai import types
        return genai, types
    except ImportError:
        raise ImportError(
            "google-genai package not found.\n"
            "Run: pip install google-genai>=1.0.0\n"
            "(The OLD package 'google-generativeai' does NOT support gemini-2.5-flash)"
        )


class GeminiClient:
    """
    Async-compatible wrapper around the new google-genai SDK.

    Supported models (set GEMINI_MODEL in .env):
      gemini-2.5-flash   ← recommended, latest, generous free tier
      gemini-2.0-flash   ← fast, very capable
      gemini-1.5-flash   ← stable, well-tested
      gemini-1.5-pro     ← highest quality, lower rate limits
    """

    def __init__(self):
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise ValueError(
                "GEMINI_API_KEY is not set. "
                "Get a free key at https://aistudio.google.com/apikey "
                "and add it to your .env file."
            )

        genai, types = _load_client()
        self._types = types

        self._client = genai.Client(api_key=api_key)
        self.model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

        logger.info(f"GeminiClient ready — model: {self.model_name}")

    def _sync_generate(self, prompt: str, system_instruction: Optional[str] = None) -> str:
        """
        Synchronous generation call (runs inside thread executor).
        Uses the new google-genai SDK's generate_content API.
        """
        types = self._types

        config_kwargs = {
            "temperature": 0.2,
            "max_output_tokens": 1024,
        }
        if system_instruction:
            config_kwargs["system_instruction"] = system_instruction

        config = types.GenerateContentConfig(**config_kwargs)

        response = self._client.models.generate_content(
            model=self.model_name,
            contents=prompt,
            config=config,
        )

        # Extract text safely
        if response.candidates:
            candidate = response.candidates[0]
            if candidate.content and candidate.content.parts:
                return "".join(
                    part.text for part in candidate.content.parts
                    if hasattr(part, "text")
                ).strip()

        # Fallback: try .text attribute
        if hasattr(response, "text") and response.text:
            return response.text.strip()

        raise RuntimeError(
            f"Gemini returned empty response. "
            f"finish_reason={response.candidates[0].finish_reason if response.candidates else 'no_candidates'}"
        )

    async def generate(self, prompt: str, system_instruction: Optional[str] = None) -> str:
        """Async wrapper — runs sync SDK call in thread executor."""
        loop = asyncio.get_event_loop()
        try:
            text = await loop.run_in_executor(
                None,
                lambda: self._sync_generate(prompt, system_instruction)
            )
            return text
        except Exception as e:
            # Log the REAL error so it appears in backend logs
            logger.error(f"Gemini generate() error [{type(e).__name__}]: {e}")
            raise RuntimeError(f"Gemini call failed: {type(e).__name__}: {e}") from e

    async def navigate_tree(self, query: str, node_context: str, children_list: str) -> dict:
        """
        Ask Gemini which child node to navigate into (core VectorlessRAG step).
        Returns: {"action": "drill"|"answer", "target": str, "confidence": float}
        """
        prompt = (
            f"You are a navigation assistant for an IIT Jammu knowledge base.\n\n"
            f"USER QUERY: {query}\n\n"
            f"CURRENT SECTION CONTENT:\n{node_context}\n\n"
            f"AVAILABLE CHILD SECTIONS:\n{children_list}\n\n"
            f"Decide:\n"
            f'1. If the answer is fully present in CURRENT SECTION CONTENT → action="answer"\n'
            f'2. If a child section is more relevant → action="drill", target=child title\n\n'
            f"Reply ONLY with valid JSON (no markdown fences):\n"
            f'{{"action":"answer or drill","target":"answer text or child title",'
            f'"confidence":0.0_to_1.0,"reason":"one sentence"}}'
        )

        try:
            raw = await self.generate(prompt)
            # Strip ```json ... ``` fences if Gemini adds them anyway
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE)
            return json.loads(raw)
        except json.JSONDecodeError:
            logger.warning(f"navigate_tree: JSON parse failed, using fallback. Raw: {raw[:200]}")
            return {"action": "answer", "target": raw, "confidence": 0.5, "reason": "parse-fallback"}
        except Exception as e:
            logger.error(f"navigate_tree error: {e}")
            return {"action": "answer", "target": "", "confidence": 0.3, "reason": f"error: {e}"}

    async def formulate_answer(self, query: str, context: str, target_language: str = "en") -> str:
        """Generate a final answer from retrieved context in the user's language."""
        lang_map = {
            "hi": "Hindi", "ur": "Urdu",    "ks": "Kashmiri", "pa": "Punjabi",
            "ta": "Tamil",  "te": "Telugu",  "bn": "Bengali",  "mr": "Marathi",
            "gu": "Gujarati","kn": "Kannada","ml": "Malayalam","ar": "Arabic",
            "zh-cn": "Chinese (Simplified)", "fr": "French",   "de": "German",
        }
        lang_name = lang_map.get(target_language, "")
        lang_instr = f"IMPORTANT: Your ENTIRE response must be in {lang_name}. " if lang_name else ""

        system = (
            "You are the official AI Assistant for IIT Jammu "
            "(Indian Institute of Technology Jammu, India). "
            "You are helpful, accurate, and friendly. "
            "Always include specific numbers, dates, and contact details from the context when available. "
            "If the context does not contain the answer, say so and suggest the official website. "
            + lang_instr
        )

        prompt = (
            f"CONTEXT FROM IIT JAMMU KNOWLEDGE BASE:\n{context}\n\n"
            f"USER QUESTION: {query}\n\n"
            f"Provide a clear, accurate answer based on the context above.\n"
            f"- Use bullet points for lists (fees, courses, eligibility)\n"
            f"- Include specific numbers, dates, and contacts\n"
            f"- Keep the answer concise but complete"
        )

        return await self.generate(prompt, system_instruction=system)


# ── Singleton ────────────────────────────────────────────────────────
_client: Optional[GeminiClient] = None


def get_gemini_client() -> GeminiClient:
    global _client
    if _client is None:
        _client = GeminiClient()
    return _client
