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

    def test_has_eval_when_symbol_appears_in_tests(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / "bot.py").write_text(FIXTURE, encoding="utf-8")
            tests = repo / "tests"
            tests.mkdir()
            (tests / "test_bot.py").write_text("def test_draft():\n    draft_reply('x')\n", encoding="utf-8")
            sites = scan(repo)
            llm = next(site for site in sites if site.kind == "llm_call")
            self.assertTrue(llm.has_eval)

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
