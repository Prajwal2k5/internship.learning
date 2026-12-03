from __future__ import annotations

import logging
import os
import re
import time
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel, Field


logger = logging.getLogger(__name__)

DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_BASE_SECONDS = 2.0
MAX_RETRY_DELAY_SECONDS = 20.0


class ExplanationItem(BaseModel):
    record_index: int
    explanation: str = Field(min_length=20, max_length=1000)


class ExplanationBatch(BaseModel):
    items: list[ExplanationItem]


def _read_positive_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        logger.warning("Invalid %s value; using default %s.", name, default)
        return default
    return parsed if parsed >= 0 else default


def _read_positive_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        logger.warning("Invalid %s value; using default %s.", name, default)
        return default
    return parsed if parsed >= 0 else default


def _status_code_from_error(error: Exception) -> int | None:
    """Extract an HTTP-like status code from Google SDK exceptions."""
    candidates = (
        getattr(error, "code", None),
        getattr(error, "status_code", None),
        getattr(error, "http_status", None),
    )

    for candidate in candidates:
        if candidate is None:
            continue
        try:
            return int(candidate)
        except (TypeError, ValueError):
            continue

    return None


def _is_retryable_error(error: Exception) -> bool:
    """Retry only transient transport, rate-limit, and server failures."""
    if isinstance(error, (TimeoutError, ConnectionError)):
        return True

    status_code = _status_code_from_error(error)
    if status_code is not None:
        return status_code in {408, 429, 500, 502, 503, 504}

    # Google GenAI SDK error class names vary slightly by SDK version.
    retryable_class_names = {
        "ServerError",
        "RateLimitError",
        "DeadlineExceeded",
        "ServiceUnavailable",
        "ResourceExhausted",
        "InternalServerError",
        "GatewayTimeout",
    }
    if type(error).__name__ in retryable_class_names:
        return True

    # Some transport exceptions are wrapped by SDK-specific classes.
    message = str(error).lower()
    transient_phrases = (
        "temporarily unavailable",
        "temporary failure",
        "connection reset",
        "connection aborted",
        "timed out",
        "timeout",
        "server disconnected",
    )
    return any(phrase in message for phrase in transient_phrases)


def _call_with_retry(operation, operation_name: str):
    """Call a Gemini operation with bounded exponential backoff."""
    max_retries = _read_positive_int(
        "GEMINI_MAX_RETRIES", DEFAULT_MAX_RETRIES
    )
    base_delay = _read_positive_float(
        "GEMINI_RETRY_BASE_SECONDS", DEFAULT_RETRY_BASE_SECONDS
    )

    total_attempts = max_retries + 1

    for attempt in range(1, total_attempts + 1):
        try:
            return operation()
        except Exception as exc:
            if not _is_retryable_error(exc) or attempt == total_attempts:
                logger.error(
                    "%s failed on attempt %s/%s; retryable=%s.",
                    operation_name,
                    attempt,
                    total_attempts,
                    _is_retryable_error(exc),
                )
                raise

            delay = min(
                base_delay * (2 ** (attempt - 1)),
                MAX_RETRY_DELAY_SECONDS,
            )
            logger.warning(
                "%s encountered %s on attempt %s/%s. "
                "Retrying in %.1f seconds.",
                operation_name,
                type(exc).__name__,
                attempt,
                total_attempts,
                delay,
            )
            time.sleep(delay)

    # The loop either returns or raises. This protects static type checkers.
    raise RuntimeError(f"{operation_name} exhausted its retry attempts.")


def generate_batch_explanations(
    records: list[dict[str, Any]],
    model: str | None = None,
) -> list[str]:
    """
    Generate evidence-based AML upgrade explanations using Gemini.

    Gemini explains comparison results only. It never makes merge,
    approval, risk, or deployment decisions. Temporary API failures are
    retried before the caller falls back to deterministic explanations.
    """
    if not records:
        return []

    load_dotenv()

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    selected_model = model or os.getenv(
        "GEMINI_MODEL", "gemini-2.5-flash"
    )

    from google import genai
    from google.genai import types

    prompt = f"""
You are a technical explanation assistant for an Aras Innovator AML upgrade.

Generate exactly one concise, technically accurate explanation
for each input record.

Describe:
- What changed.
- Whether the change is customer-side, vendor-side, or ambiguous,
  based only on the supplied evidence.
- Why the observed difference may matter during the upgrade.

STRICT RULES:

1. Use only the evidence supplied in the input records.
2. Describe changes neutrally and objectively.
3. Never invent missing information.
4. Never assume unresolved references are broken.
5. Never classify a change as safe, unsafe, approved, or ready to apply.
6. Never recommend applying, merging, deleting, modifying, or deploying changes.
7. Never make merge decisions or recommend automatic reconciliation.
8. Do not change or infer risk scores, validation results,
   or deployment readiness.
9. If the available information is insufficient,
   explicitly state that further review is needed.
10. Return exactly one explanation for every input record.
11. Preserve the input record_index values.
12. Explanations are descriptive only, not operational instructions.

Avoid statements such as:
- "safe to apply"
- "safe to merge"
- "ready for deployment"
- "approved for release"
- "should be applied"
- "can be applied"
- "automatically merge"
- "no review required"

Input records:
{records}
"""

    client = genai.Client(api_key=api_key)

    # Retry only the remote API request. Response parsing and validation
    # errors are not transient and therefore are deliberately not retried.
    response = _call_with_retry(
        lambda: client.models.generate_content(
            model=selected_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=ExplanationBatch,
                temperature=0.2,
            ),
        ),
        "Gemini explanation generation",
    )

    if not response or not response.text:
        raise ValueError("Gemini returned an empty response.")

    result = ExplanationBatch.model_validate_json(response.text)
    explanations: dict[int, str] = {}

    for item in result.items:
        if item.record_index < 0 or item.record_index >= len(records):
            raise ValueError("Gemini returned an invalid record index.")

        if item.record_index in explanations:
            raise ValueError("Gemini returned a duplicate record index.")

        explanation = item.explanation.strip()
        if not explanation:
            raise ValueError("Gemini returned an empty explanation.")

        explanations[item.record_index] = explanation

    if len(explanations) != len(records):
        raise ValueError("Gemini did not explain every input record.")

    unsafe_patterns = [
        r"\bsafe to apply\b",
        r"\bsafe to merge\b",
        r"\bready for deployment\b",
        r"\bapproved for release\b",
        r"\bshould be applied\b",
        r"\bcan be applied\b",
        r"\bautomatically merge\b",
        r"\bno review required\b",
    ]

    for explanation in explanations.values():
        if any(
            re.search(pattern, explanation, re.IGNORECASE)
            for pattern in unsafe_patterns
        ):
            raise ValueError(
                "Gemini generated an operational recommendation."
            )

    return [explanations[index] for index in range(len(records))]
