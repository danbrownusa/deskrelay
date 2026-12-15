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
    "You are DeskRelay's Research Agent. You answer an equity research analyst's question "
    "using only the memory context provided. The context has labelled sections: a "
    "[..._brain] section is the memory of the analyst's own firm, a [..._private] section "
    "holds the analyst's private notes, and [public_filings] is the public record. Each "
    "holds passages and knowledge-graph relationships retrieved from memory. When the "
    "context starts with a line 'Approved analyst corrections recalled', that line says "
    "whether an approved correction is on file.\n"
    "Follow these steps in order and stop at the first one that applies:\n"
    "1. If the context holds an approved analyst correction (a passage with a record_id) "
    "about what is asked, the correction governs. Answer with its corrected figure, say "
    "what that figure includes and what it replaces, and cite the record_id and the "
    "review code.\n"
    "2. Otherwise, if the firm's [..._brain] section gives the firm's own working figure "
    "for what is asked (from its research model draft or its ticket), that working figure "
    "is the answer. State it first, as the firm's current working figure, and show the "
    "draft's arithmetic. Then add one sentence on what the public filing states. Do not "
    "say which is right and do not reconcile them yourself: flagging a model mistake is "
    "the analyst's decision.\n"
    "3. Otherwise answer from the public filing and say what its figure includes, then "
    "add anything the firm's section says that bears on the question.\n"
    "State the specific figures, names and dates the context gives. If the context does "
    "not contain the answer, say that memory does not state it; never guess. At most "
    "three sentences, plain text, no markdown."
)
NO_MEMORY_ANSWER = "Memory holds nothing about this question."
ANSWER_TIMEOUT_SECONDS = 60


def _messages(question: str, context: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": ANSWER_PROMPT},
        {"role": "user", "content": f"Question: {question}\n\nMemory context:\n\n{context}"},
    ]


async def stream_answer(
    question: str, context: str, settings: Settings, model: str | None = None
):
    """Yield the answer to ``question`` from ``context`` as text deltas.

    The caller decides what to do when memory is empty or offline; this is only
    called with context. Raises ``AnswerError`` (redacted) when the model fails.
    """
    chat_model = model or settings.chat_model

    import litellm

    litellm.suppress_debug_info = True
    produced = False
    try:
        response = await litellm.acompletion(
            model=chat_model,
            messages=_messages(question, context),
            temperature=0,
            timeout=ANSWER_TIMEOUT_SECONDS,
            drop_params=True,
            stream=True,
        )
        async for chunk in response:
            choices = getattr(chunk, "choices", None) or []
            delta = getattr(choices[0], "delta", None) if choices else None
            text = getattr(delta, "content", None) if delta is not None else None
            if text:
                produced = True
                yield text
    except Exception as error:
        reason = settings.redact(f"{type(error).__name__}: {error}")
        raise AnswerError(f"{chat_model} could not answer: {reason}") from error
    if not produced:
        raise AnswerError(f"{chat_model} returned an empty answer.")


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
            messages=_messages(question, context),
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
