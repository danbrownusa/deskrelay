"""Answer a question from recalled memory, with the app's chat model.

``MemoryGateway.recall`` returns context only: Cognee writes no answer. This module
hands that context to the chat model (the first entry of ``CHAT_MODELS``, called
through LiteLLM, which reads the provider key that ``.env`` put in the environment)
and asks for an answer grounded in it. When memory returned nothing, no model is
called and the answer says so, so nothing is invented from an empty memory.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from deskrelay.config import Settings
from deskrelay.memory import RecallResult

ANSWER_PROMPT = (
    "You answer questions for equity research analysts using only the memory context "
    "provided. The context is grouped by dataset, each group under a [dataset] label, and "
    "holds knowledge-graph relationships and passages retrieved from memory. State the "
    "specific figures, names and dates the context gives, and say what each figure "
    "includes or excludes when the context says so. If the context does not contain the "
    "answer, say that memory does not state it; never guess. Answer in one or two sentences."
)
NO_MEMORY_ANSWER = "Memory holds nothing about this question."
ANSWER_TIMEOUT_SECONDS = 60


class AnswerError(RuntimeError):
    """The chat model could not answer. The message is redacted and safe to show."""


@dataclass(frozen=True)
class Answer:
    text: str
    model: str | None  # None when memory was empty and no model was called
    seconds: float = 0.0


async def answer_from_memory(
    question: str, recall: RecallResult, settings: Settings, model: str | None = None
) -> Answer:
    """Answer ``question`` from the context in ``recall`` and nothing else.

    ``model`` is a LiteLLM model id; it defaults to ``settings.chat_model``.
    """
    context = recall.context
    if not context:
        return Answer(text=NO_MEMORY_ANSWER, model=None)
    chat_model = model or settings.chat_model

    import litellm

    litellm.suppress_debug_info = True
    started = time.perf_counter()
    try:
        response = await litellm.acompletion(
            model=chat_model,
            messages=[
                {"role": "system", "content": ANSWER_PROMPT},
                {
                    "role": "user",
                    "content": f"Question: {question}\n\nMemory context:\n\n{context}",
                },
            ],
            temperature=0,
            timeout=ANSWER_TIMEOUT_SECONDS,
            drop_params=True,  # a model that rejects temperature still answers
        )
        text = (response.choices[0].message.content or "").strip()
    except Exception as error:
        reason = settings.redact(f"{type(error).__name__}: {error}")
        raise AnswerError(f"{chat_model} could not answer: {reason}") from error
    if not text:
        raise AnswerError(f"{chat_model} returned an empty answer.")
    return Answer(text=text, model=chat_model, seconds=round(time.perf_counter() - started, 2))
