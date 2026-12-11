"""Interactive CLI walkthrough demonstrating TripPilot's Human-in-the-Loop (HITL) booking gate.

Run locally after configuring ``GOOGLE_API_KEY`` (or Vertex AI ADC):
    uv run python scripts/run_hitl_demo.py
"""

from __future__ import annotations

import asyncio
import sys
import uuid

from google.adk import Runner
from google.genai import types as genai_types

from app.agent import app as trippilot_app
from app.memory.async_consolidator import get_async_memory_consolidator
from app.storage.memory_service import create_memory_service
from app.storage.session_factory import create_session_service


def _find_confirmation_call(event) -> tuple[str, dict] | None:
    content = getattr(event, "content", None)
    parts = getattr(content, "parts", None) if content is not None else None
    if not parts:
        return None
    for part in parts:
        fc = getattr(part, "function_call", None)
        if fc is not None and fc.name == "adk_request_confirmation":
            return fc.id, dict(fc.args or {})
    return None


async def run_demo() -> None:
    session_service = create_session_service()
    memory_service = create_memory_service()
    runner = Runner(
        app=trippilot_app,
        session_service=session_service,
        memory_service=memory_service,
    )

    user_id = "demo_traveler"
    session_id = f"demo-{uuid.uuid4().hex[:8]}"
    await session_service.create_session(
        app_name=trippilot_app.name,
        user_id=user_id,
        session_id=session_id,
    )

    prompts = [
        (
            "Plan a 4-day culinary and museum trip from SFO to Tokyo (NRT) "
            "from 2027-04-10 to 2027-04-14 for 2 travelers under $3,400. "
            "We are vegetarian and prefer boutique hotels near transit."
        ),
        (
            "Great! Please book flight FL-SFO-NRT-101 and Hotel Hinoki Shinjuku (HTL-TYO-01) "
            "under traveler name Alex Rivera for 2027-04-10 to 2027-04-14 for 2 travelers "
            "at the quoted total."
        ),
    ]

    for prompt in prompts:
        sys.stdout.write(f"\n[USER] {prompt}\n")
        message = genai_types.Content(
            role="user", parts=[genai_types.Part(text=prompt)]
        )

        pending_confirmation: tuple[str, dict] | None = None
        async for event in runner.run_async(
            user_id=user_id, session_id=session_id, new_message=message
        ):
            conf = _find_confirmation_call(event)
            if conf is not None:
                pending_confirmation = conf
            if event.content and event.content.parts:
                for part in event.content.parts:
                    if part.text:
                        sys.stdout.write(f"[{event.author}] {part.text}\n")

        if pending_confirmation is not None:
            call_id, args = pending_confirmation
            sys.stdout.write(
                f"\n=== HITL CONFIRMATION GATE PAUSED ===\nDetails: {args}\n"
            )
            answer = input("Approve this booking charge? [y/N]: ").strip().lower()
            confirmed = answer in {"y", "yes"}
            resume_message = genai_types.Content(
                role="user",
                parts=[
                    genai_types.Part(
                        function_response=genai_types.FunctionResponse(
                            id=call_id,
                            name="adk_request_confirmation",
                            response={"confirmed": confirmed},
                        )
                    )
                ],
            )
            async for event in runner.run_async(
                user_id=user_id, session_id=session_id, new_message=resume_message
            ):
                if event.content and event.content.parts:
                    for part in event.content.parts:
                        if part.text:
                            sys.stdout.write(f"[{event.author}] {part.text}\n")

    await get_async_memory_consolidator().close()


if __name__ == "__main__":
    asyncio.run(run_demo())
