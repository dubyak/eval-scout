import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eval_scout.scan import scan
from eval_scout.types import site_id


FIXTURE = '''
import json

SYSTEM_PROMPT = "You classify tickets. Return JSON."

TOOLS = [{
    "name": "lookup",
    "description": "Look something up",
    "parameters": {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]},
}]

class Completions:
    def create(self, **kwargs):
        raise RuntimeError("no network")

class Chat:
    def __init__(self):
        self.completions = Completions()

class Client:
    def __init__(self):
        self.chat = Chat()

client = Client()

def draft_reply(text):
    prompt = SYSTEM_PROMPT
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt + text}],
        tools=TOOLS,
    )
    return json.loads(response)
'''


class ScanTest(unittest.TestCase):
    def test_detects_openai_prompt_tool_and_parser(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / "bot.py").write_text(FIXTURE, encoding="utf-8")
            sites = scan(repo)
            kinds = {(site.kind, site.loc.symbol or site.prompt_ref.symbol if site.prompt_ref else None) for site in sites}
            self.assertTrue(any(site.kind == "llm_call" and site.sdk == "openai" for site in sites))
            self.assertTrue(any(site.kind == "prompt" for site in sites))
            self.assertTrue(any(site.kind == "tool" for site in sites))
            self.assertTrue(any(site.kind == "parser" and site.loc.symbol == "draft_reply" for site in sites))
            llm = next(site for site in sites if site.kind == "llm_call")
            self.assertEqual(llm.id, site_id("bot.py", "draft_reply", "llm_call"))
            self.assertFalse(llm.has_eval)

    def test_has_eval_ignores_plain_unit_test_but_matches_eval_file(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / "bot.py").write_text(FIXTURE, encoding="utf-8")
            tests = repo / "tests"
            tests.mkdir()
            (tests / "test_bot.py").write_text("def test_draft():\n    draft_reply('x')\n", encoding="utf-8")
            sites = scan(repo)
            llm = next(site for site in sites if site.kind == "llm_call")
            self.assertFalse(llm.has_eval)

            evals = repo / "evals"
            evals.mkdir()
            (evals / "eval_draft.py").write_text("def detects_bad(trace):\n    # for draft_reply\n    return False\n", encoding="utf-8")
            sites2 = scan(repo)
            llm2 = next(site for site in sites2 if site.kind == "llm_call")
            self.assertTrue(llm2.has_eval)

    def test_detects_typescript_vercel_ai_and_retrieval(self):
        ts_code = '''
import { streamText, tool } from "ai";
import { createOpenRouter } from "@openrouter/ai-sdk-provider";

export const ASK_MODEL = "google/gemini-3.5-flash-lite";
export const SYSTEM_PROMPT = "Answer from sources only.";

export function createLiveAgent() {
  return {
    async *run(message: string) {
      span.setAttributes({ "openinference.span.kind": "RETRIEVER" });
      const res = streamText({
        model: createOpenRouter({ apiKey: "x" }).chat(ASK_MODEL),
        system: SYSTEM_PROMPT,
        tools: { search: tool({ description: "search", parameters: {} }) },
      });
      return JSON.parse(String(res));
    },
  };
}
'''
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / "agent.ts").write_text(ts_code, encoding="utf-8")
            sites = scan(repo)
            llm = [s for s in sites if s.kind == "llm_call"]
            self.assertEqual(len(llm), 1)
            self.assertEqual(llm[0].sdk, "vercel-ai-openrouter")
            self.assertEqual(llm[0].model, "google/gemini-3.5-flash-lite")
            self.assertTrue(any(s.kind == "retrieval" for s in sites))
            self.assertTrue(any(s.kind == "tool" for s in sites))
            self.assertTrue(any(s.kind == "parser" for s in sites))
            self.assertTrue(any(s.kind == "prompt" for s in sites))

    def test_detects_openai_agents_sdk_patterns(self):
        agents_code = '''
from agents import Agent, Runner, function_tool

MODEL = "gpt-5.2"

@function_tool(name_override="cancel_flight")
async def cancel_flight(flight_id: str) -> str:
    return f"Cancelled {flight_id}"

def booking_instructions(ctx, agent) -> str:
    return "You handle bookings."

booking_agent = Agent(
    name="Booking Agent",
    model=MODEL,
    instructions=booking_instructions,
    tools=[cancel_flight],
    output_type=dict,
)

async def handle_chat(msg: str):
    res = await Runner.run(booking_agent, msg)
    return res.final_output_as(dict)
'''
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / "agents_app.py").write_text(agents_code, encoding="utf-8")
            sites = scan(repo)
            llm_sites = [s for s in sites if s.kind == "llm_call"]
            self.assertEqual(len(llm_sites), 2)
            self.assertTrue(all(s.sdk == "openai-agents" for s in llm_sites))
            agent_site = next(s for s in llm_sites if s.loc.symbol == "booking_agent")
            self.assertEqual(agent_site.model, "gpt-5.2")
            self.assertIsNotNone(agent_site.prompt_ref)
            self.assertTrue(any(s.kind == "tool" and s.loc.symbol == "cancel_flight" for s in sites))
            self.assertTrue(any(s.kind == "prompt" and s.loc.symbol == "booking_instructions" for s in sites))
            self.assertTrue(any(s.kind == "parser" for s in sites))

    def test_skips_venv(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / "bot.py").write_text(FIXTURE, encoding="utf-8")
            venv = repo / ".venv" / "lib"
            venv.mkdir(parents=True)
            (venv / "hidden.py").write_text(FIXTURE, encoding="utf-8")
            sites = scan(repo)
            self.assertTrue(all(site.loc.path == "bot.py" for site in sites))


if __name__ == "__main__":
    unittest.main()
