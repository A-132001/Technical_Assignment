"""
AI / LLM service for the audit-log chatbot endpoint.

Uses the OpenAI-compatible API so it works with:
  - OpenAI (gpt-4o, gpt-4o-mini, …)
  - Google Gemini  (gemini-1.5-flash, …) via its OpenAI-compatible endpoint
  - Anthropic Claude via its OpenAI-compatible endpoint
  - Any other OpenAI-compatible provider

Set OPENAI_API_KEY, OPENAI_BASE_URL, and OPENAI_MODEL in .env.
If OPENAI_API_KEY is empty the service returns a mock response so the app
stays functional without an LLM key (useful in CI / tests).
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from datetime import date, datetime

from app.config import settings


def _build_system_prompt(today: date) -> str:
    return (
        f"You are an activity analyst for a multi-tenant SaaS platform. "
        f"Today's date is {today.isoformat()}. "
        "The user will ask questions about the audit logs for their organization. "
        "Answer concisely and factually based only on the log data provided. "
        "If the information is not present in the logs, say so."
    )


def _format_logs(logs: list[dict]) -> str:
    if not logs:
        return "No audit log entries found for today."
    lines = []
    for log in logs:
        ts = log.get("created_at", "")
        if isinstance(ts, datetime):
            ts = ts.isoformat()
        lines.append(
            f"[{ts}] action={log.get('action', '')} "
            f"user_id={log.get('user_id', '')} "
            f"details={json.dumps(log.get('details') or {})}"
        )
    return "\n".join(lines)


async def ask_llm(
    question: str,
    logs: list[dict],
    stream: bool = False,
) -> str | AsyncGenerator[str, None]:
    """
    Send `question` + today's audit logs to the configured LLM.

    Returns:
      - A plain string when stream=False
      - An async generator of text chunks when stream=True
    """
    if not settings.OPENAI_API_KEY:
        # No key configured – return a helpful mock response
        if stream:
            return _mock_stream(question, logs)
        return _mock_response(question, logs)

    from openai import AsyncOpenAI

    client = AsyncOpenAI(
        api_key=settings.OPENAI_API_KEY,
        base_url=settings.OPENAI_BASE_URL,
    )

    messages = [
        {"role": "system", "content": _build_system_prompt(date.today())},
        {
            "role": "user",
            "content": (
                f"Audit logs for today:\n\n{_format_logs(logs)}\n\n"
                f"Question: {question}"
            ),
        },
    ]

    if stream:
        return _openai_stream(client, messages)

    response = await client.chat.completions.create(
        model=settings.OPENAI_MODEL,
        messages=messages,
        stream=False,
    )
    return response.choices[0].message.content or ""


async def _openai_stream(client, messages: list[dict]) -> AsyncGenerator[str, None]:
    async with client.chat.completions.stream(
        model=settings.OPENAI_MODEL,
        messages=messages,
    ) as stream_ctx:
        async for chunk in stream_ctx:
            delta = chunk.choices[0].delta.content
            if delta:
                yield delta


def _mock_response(question: str, logs: list[dict]) -> str:
    count = len(logs)
    return (
        f"[Mock LLM – no OPENAI_API_KEY set]\n"
        f"You asked: '{question}'\n"
        f"Today there are {count} audit log entries in this organization."
    )


async def _mock_stream(question: str, logs: list[dict]) -> AsyncGenerator[str, None]:
    response = _mock_response(question, logs)
    for word in response.split(" "):
        yield word + " "
