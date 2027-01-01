import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import launch_gate as lg  # noqa: E402

PY = "from openai import OpenAI\nclient = OpenAI()\n"


def run(files, spec=None):
    with tempfile.TemporaryDirectory() as d:
        for name, text in files.items():
            p = Path(d) / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        r = lg.audit(d, spec)
    return r, {c.id: c for c in r["checks"]}


class Examples(unittest.TestCase):
    def test_broken_bot_is_no_go(self):
        r = lg.audit(ROOT / "examples/support-bot")
        self.assertEqual(r["verdict"], lg.NO_GO)
        self.assertEqual([p["kept"] for p in r["promises"]], [False] * 5)

    def test_fixed_bot_is_go(self):
        r = lg.audit(ROOT / "examples/support-bot-fixed")
        self.assertEqual(r["verdict"], lg.GO)
        self.assertTrue(all(p["kept"] for p in r["promises"]))


class Checks(unittest.TestCase):
    def test_repo_without_ai(self):
        r, _ = run({"a.py": "print('hi')\n"})
        self.assertEqual(r["verdict"], lg.NOTHING)

    def test_injection_direct_and_through_a_variable(self):
        _, c = run({"a.py": PY + "m = [{'role': 'system', 'content': f'Help {user_input}'}]\n"})
        self.assertEqual(c["injection"].status, lg.FAIL)
        _, c = run({"a.py": PY + "sp = 'Help ' + query\nm = [{'role': 'system', 'content': sp}]\n"})
        self.assertEqual(c["injection"].findings[0].where, "a.py:3")

    def test_injection_allows_fixed_parts_and_user_role(self):
        _, c = run({"a.py": PY + "m = [{'role': 'system', 'content': f'Today is {today}'}, {'role': 'user', 'content': f'{user_input}'}]\n"})
        self.assertEqual(c["injection"].status, lg.PASS)

    def test_injection_js(self):
        js = "import OpenAI from 'openai'\nconst sp = `Help ${userInput}`\ngenerateText({ system: sp, maxTokens: 5 })\n"
        _, c = run({"a.ts": js})
        self.assertEqual(c["injection"].findings[0].where, "a.ts:2")

    def test_output_execution(self):
        call = "r = client.responses.create(model='m', input='x', max_output_tokens=5)\n"
        _, c = run({"a.py": PY + call + "code = r.output_text\nexec(code)\n"})
        self.assertEqual(c["output"].status, lg.FAIL)
        _, c = run({"a.py": PY + call + "exec(other)\n"})
        self.assertEqual(c["output"].status, lg.WARN)

    def test_secret_is_found_and_masked(self):
        key = "sk-" + "ant-" + "a1B2" * 8
        _, c = run({"a.py": PY, "conf.yaml": f"key: {key}\n"})
        self.assertEqual(c["secrets"].status, lg.FAIL)
        self.assertNotIn(key, c["secrets"].findings[0].what)

    def test_logging_ignores_error_messages(self):
        js = "import OpenAI from 'openai'\nconsole.error(`failed: ${err.message}`)\n"
        _, c = run({"a.ts": js})
        self.assertEqual(c["logging"].status, lg.PASS)
        _, c = run({"a.ts": js + "console.log(latestMessage)\n"})
        self.assertEqual(c["logging"].status, lg.WARN)

    def test_cap(self):
        call = "client.chat.completions.create(model='m', messages=[]{})\n"
        self.assertEqual(run({"a.py": PY + call.format("")})[1]["cost-cap"].status, lg.WARN)
        self.assertEqual(run({"a.py": PY + call.format(", max_tokens=9")})[1]["cost-cap"].status, lg.PASS)
        self.assertEqual(run({"a.py": PY + call.format(", **opts")})[1]["cost-cap"].status, lg.PASS)

    def test_timeout_must_belong_to_the_model_client(self):
        self.assertEqual(run({"a.py": PY + "sock.connect(timeout=5)\n"})[1]["timeout"].status, lg.WARN)
        self.assertEqual(run({"a.py": "from openai import OpenAI\nc = OpenAI(timeout=5)\n"})[1]["timeout"].status, lg.PASS)

    def test_floating_model_and_ignore_comment(self):
        line = "m = 'claude-3-5-sonnet-latest'"
        self.assertEqual(run({"a.py": PY + line + "\n"})[1]["model-pin"].status, lg.WARN)
        self.assertEqual(run({"a.py": PY + line + "  # launch-gate: ignore\n"})[1]["model-pin"].status, lg.PASS)

    def test_promise_out_of_scope_is_not_a_promise(self):
        r, _ = run({"a.py": PY, "PRD.md": "- Kill switch is out of scope for now\n"})
        self.assertEqual(r["promises"], [])

    def plan(self, spec):
        """What the launch plan lacks: h = how people hear, s = what gets them to start, n = a success number."""
        found = run({"a.py": PY, "PRD.md": spec})[1]["launch-plan"].findings
        return "".join(k for k, w in (("h", "hear"), ("s", "start,"), ("n", "success")) if any(w in f.what for f in found))

    def test_launch_plan(self):
        for want, spec in [
            ("", "- Launch: email all customers\n- Free trial for 14 days\n- 30% of customers use it within 8 weeks"),
            ("hsn", "- Quality: 90% of evals pass before launch.\n- Cost: under $0.02 per chat.\n- Requests time out after 15 seconds."),
            ("hsn", "## Launch plan\nTBD\n## Success metrics\nTBD"),
            ("hsn", "## Non-goals\n- Email launch to all users\n- Free trial\n- Target: 500 sign-ups"),
            ("hsn", "Answers customer questions by email. Does anyone use it?"),
            ("hsn", "## Success metrics\n- [30% of users adopt it]\n## GTM\n- [email, in-app banner]"),
            ("sn", "## Go-to-market\n- In-app banner and a LinkedIn post"),
            ("hs", "- 60% of SmartLink customers using reordering within six months"),
            ("hs", "## Success metrics\n- 20% fewer tickets by June"),
            ("hs", "- Success: cut reply time from 4 minutes to 2"),
            ("hsn", "## Pain points\n- Complex onboarding, and 40% of users drop off"),
            ("hsn", "### Step 3: Metrics\n> 4. Track adoption and retention"),
            ("hn", "- New users get a product tour"),
            ("hsn", "We have no launch email or trial planned. We don't have a target of 500 sign-ups."),
        ]:
            self.assertEqual(self.plan(spec), want, spec)
        self.assertEqual(run({"a.py": PY})[1]["launch-plan"].status, lg.WARN)

    def test_twilio_messages_create_is_not_a_model_call(self):
        r, _ = run({"a.py": "import twilio\nc.messages.create(to='x', body='y')\n"})
        self.assertEqual(r["verdict"], lg.NOTHING)


class Cli(unittest.TestCase):
    def call(self, *argv):
        out = StringIO()
        with redirect_stdout(out):
            code = lg.main(list(argv))
        return code, out.getvalue()

    def test_exit_codes_and_formats(self):
        bad, good = str(ROOT / "examples/support-bot"), str(ROOT / "examples/support-bot-fixed")
        self.assertEqual(self.call(bad)[0], 1)
        self.assertEqual(self.call(good, "--strict")[0], 0)
        self.assertEqual(json.loads(self.call(bad, "--format", "json")[1])["verdict"], "NO-GO")
        self.assertIn("| FAIL | Evals exist |", self.call(bad, "--format", "md")[1])


if __name__ == "__main__":
    unittest.main()
