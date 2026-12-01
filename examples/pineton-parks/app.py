"""Pineton Parks reservation assistant.

A tiny fictional example for Eval Scout. The client stubs share the call
shape of common SDKs so the scanner can find them. They never touch the
network. Saved traces are synthetic.
"""

from __future__ import annotations

import argparse
import json

CLASSIFY_PROMPT = """You classify resident messages for Pineton Parks.
Categories: hours, book, cancel, permit.
Message: {message}
Return JSON with keys intent and park.
"""

REPLY_PROMPT = """You draft a JSON reply for a Pineton Parks request.
Use only hours returned by lookup_hours. Never invent hours.
If a permit is required, say so before confirming a booking.
Request: {message}
Intent: {intent}
Tool result: {tool_result}
Return JSON with keys park, message, hours, permit_required, confirmation.
"""

TOOLS = [
    {
        "name": "lookup_hours",
        "description": "Look up opening hours for a Pineton Parks shelter or picnic area.",
        "parameters": {
            "type": "object",
            "properties": {"park_name": {"type": "string"}},
            "required": ["park_name"],
        },
    },
    {
        "name": "book_shelter",
        "description": "Book a picnic shelter on a date if it is available.",
        "parameters": {
            "type": "object",
            "properties": {
                "park_name": {"type": "string"},
                "date": {"type": "string"},
            },
            "required": ["park_name", "date"],
        },
    },
]

HOURS = {
    "Riverside Shelter": "8am-6pm",
    "Hilltop Pavilion": "9am-8pm",
    "Mill Pond Picnic Area": "7am-7pm",
}

PERMIT_REQUIRED = {"Hilltop Pavilion"}


class Completions:
    def create(self, *, model, messages, **kwargs):
        raise RuntimeError("This example does not call a model. Use the saved traces.")


class Chat:
    def __init__(self):
        self.completions = Completions()


class Client:
    def __init__(self):
        self.chat = Chat()


client = Client()


def lookup_hours(park_name: str) -> dict:
    hours = HOURS.get(park_name)
    if hours is None:
        return {"park": park_name, "hours": None, "found": False}
    return {
        "park": park_name,
        "hours": hours,
        "found": True,
        "permit_required": park_name in PERMIT_REQUIRED,
    }


def write_confirmation(record: dict) -> dict:
    """Stand in for writing a confirmation the resident will see."""
    return dict(record)


def classify_intent(message: str) -> dict:
    prompt = CLASSIFY_PROMPT.format(message=message)
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
    )
    return json.loads(response.choices[0].message.content)


def draft_reply(message: str, intent: str, park_name: str) -> dict:
    tool_result = lookup_hours(park_name)
    prompt = REPLY_PROMPT.format(
        message=message,
        intent=intent,
        tool_result=json.dumps(tool_result),
    )
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        tools=TOOLS,
    )
    data = json.loads(response.choices[0].message.content)
    data["tool_result"] = tool_result
    return write_confirmation(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pineton Parks reservation assistant")
    parser.add_argument("message", help="Resident message")
    args = parser.parse_args(argv)
    classified = classify_intent(args.message)
    park = classified.get("park") or ""
    result = draft_reply(args.message, classified.get("intent") or "hours", park)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
