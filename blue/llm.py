"""
Blue Robot LLM transport
========================
The abandonable streaming call to LM Studio that background work (continuity
reflection) uses to get out of a live turn's way. The chat client itself is
LMStudioClient in bluetools.py.

This module used to carry a second LMStudioClient, with its own call_llm and
settings, that nothing in Blue called (removed 2026-12-15): a transport fix
made there tested green and changed nothing.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List

from . import lm_model


def stream_abandonable(
    url: str,
    payload: Dict[str, Any],
    timeout: float,
    should_cancel: Callable[[], bool],
) -> Dict[str, Any]:
    """Stream a completion, dropping it the moment the caller says to.

    Assembled into exactly what a blocking call returns, so callers see no
    difference apart from the extra ``cancelled`` outcome. Cancellation is
    checked per streamed line: a reasoning model emits them steadily, so the
    model is handed back within a token of the request. Measured against
    LM Studio: a live turn arriving 2s into a 17s reflection waited 16.9s
    without this and 0.7s with it.

    There is no retry loop — an abandoned background job is requeued by its
    owner, and retrying a call that was cancelled for being in the way would
    put it straight back in the way.

    Reasoning deltas are accumulated separately and returned under
    ``reasoning_content``, matching the blocking response shape: a reflection's
    JSON sometimes lands inside the think block, and the parser looks there.

    LMStudioClient.chat in bluetools.py calls this when it is given
    ``should_cancel``.
    """
    payload = {**payload, "stream": True}
    parts: List[str] = []
    reasoning: List[str] = []
    finish_reason = None
    try:
        # A refusal for want of a loaded model is asked again naming one
        # (Bionic loads models only on request: see lm_model.py).
        with lm_model.post(url, payload,
                           timeout=timeout, stream=True) as response:
            response.raise_for_status()
            for raw in response.iter_lines():
                if should_cancel():
                    # Closing the connection is what actually stops the
                    # generation; returning early alone would leave the model
                    # busy for the foreground caller we just yielded to.
                    response.close()
                    return {"cancelled": True,
                            "partial_chars": sum(len(p) for p in parts)}
                if not raw or not raw.startswith(b"data: "):
                    continue
                body = raw[6:].strip()
                if body == b"[DONE]":
                    break
                try:
                    chunk = json.loads(body)
                except ValueError:
                    continue
                choice = (chunk.get("choices") or [{}])[0]
                finish_reason = choice.get("finish_reason") or finish_reason
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    parts.append(delta["content"])
                if delta.get("reasoning_content"):
                    reasoning.append(delta["reasoning_content"])
    except Exception as exc:
        return {"error": f"LLM stream failed: {exc}"}

    message: Dict[str, Any] = {"role": "assistant", "content": "".join(parts)}
    if reasoning:
        message["reasoning_content"] = "".join(reasoning)
    return {"choices": [{"message": message,
                         "finish_reason": finish_reason or "stop"}]}
