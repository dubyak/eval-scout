import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eval_scout.rank import rank
from eval_scout.scan import scan

APP = '''
import argparse
import json

REPLY_PROMPT = "You draft a JSON reply. Return JSON."

class Completions:
    def create(self, **kwargs):
        raise RuntimeError("no network")

class Chat:
    def __init__(self):
        self.completions = Completions()

client = type("Client", (), {"chat": Chat()})()

def lookup_hours(name):
    return {"hours": "8am-6pm"}

def write_confirmation(record):
    return record

def classify_intent(message):
    response = client.chat.completions.create(model="x", messages=[])
    return json.loads(response)

def draft_reply(message):
    tool_result = lookup_hours("Riverside")
    response = client.chat.completions.create(model="x", messages=[REPLY_PROMPT])
    data = json.loads(response)
    return write_confirmation(data)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("message")
    draft_reply("hi")

if __name__ == "__main__":
    main()
'''


class RankTest(unittest.TestCase):
    def test_draft_reply_outranks_classify(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / "app.py").write_text(APP, encoding="utf-8")
            ranked = rank(scan(repo), repo)
            llm = [item for item in ranked if item.site.kind == "llm_call"]
            self.assertGreaterEqual(len(llm), 2)
            self.assertEqual(llm[0].site.loc.symbol, "draft_reply")
            self.assertIn("user-facing", llm[0].reason)
            self.assertIn("writes a confirmation", llm[0].reason)
            self.assertGreater(llm[0].score, llm[1].score)


if __name__ == "__main__":
    unittest.main()
