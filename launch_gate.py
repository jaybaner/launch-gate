"""launch-gate: is this AI feature ready to ship?

Reads a codebase and a product spec, and prints a one-page go / no-go scorecard.
Static checks only: no network calls, no model calls, no dependencies.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

__version__ = "0.2.0"

PASS, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"
GO, FIX, NO_GO, NOTHING = "GO", "GO WITH FIXES", "NO-GO", "NO AI CODE FOUND"

SKIP_DIRS = {
    ".git", "node_modules", "venv", ".venv", "env", "dist", "build", ".next", "out",
    "__pycache__", "site-packages", "vendor", "coverage", ".tox", ".mypy_cache",
}
CODE_EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
TEXT_EXT = CODE_EXT | {".json", ".yaml", ".yml", ".toml", ".env", ".ini", ".cfg", ".sh", ".txt"}
MAX_BYTES = 1_000_000
IGNORE_MARK = "launch-gate: ignore"
SPEC_NAMES = re.compile(r"^(prd|spec|product[-_ ]?spec|requirements[-_ ]?doc)([-_ ].*)?\.md$", re.I)

AI_IMPORT = re.compile(
    r"^\s*(?:from|import)\s+(openai|anthropic|claude_agent_sdk|claude_code_sdk|litellm|langchain\w*|google\.genai|google\.generativeai"
    r"|mistralai|cohere|groq|ollama|together)\b"
    r"|(?:from|require\()\s*['\"](openai|@anthropic-ai/[\w-]+|ai|@ai-sdk/[\w-]+|@google/gen\w+|@langchain/[\w-]+)['\"]",
    re.M,
)
UNTRUSTED = {
    "user", "input", "query", "question", "message", "msg", "request", "req", "body", "document",
    "doc", "email", "comment", "html", "page", "webpage", "ticket", "review", "transcript", "upload",
}
SENSITIVE = {"prompt", "messages", "message", "completion", "question", "transcript", "email", "conversation"}
SECRETS = [
    ("Anthropic key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}")),
    ("OpenAI key", re.compile(r"sk-(?:proj-)?[A-Za-z0-9_]{32,}")),
    ("AWS key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Google key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36}\b")),
]
KILL_SWITCH = re.compile(
    r"feature[-_ ]?flag|kill[-_ ]?switch|launchdarkly|growthbook|statsig|unleash|posthog.*flag"
    r"|(?:\bai|llm|assistant|bot|copilot)[-_]?(?:enabled|disabled)|(?:enable|disable)[-_]?(?:ai|llm|assistant|bot)\b", re.I)
CAP_ARGS = {"max_tokens", "max_completion_tokens", "max_output_tokens", "max_tokens_to_sample"}
OPAQUE_ARGS = {"config", "generation_config"}
CAP_TEXT = re.compile(r"max_?(?:completion_?|output_?)?tokens", re.I)
AI_CLIENT = re.compile(r"(?:^|\.)(?:Async)?(?:OpenAI|AzureOpenAI|Anthropic|AnthropicBedrock|AnthropicVertex|Mistral|Groq|Together|Client"
                       r"|Chat[A-Z]\w+|with_options)$")
JS_CLIENT = re.compile(r"\bnew\s+(?:OpenAI|AzureOpenAI|Anthropic|Mistral|Groq|Together|GoogleGenAI|Chat[A-Z]\w+)\s*\(")
JS_TIMEOUT = re.compile(r"\btimeout(?:Ms)?\b\s*[:,}]|AbortSignal|abortSignal")
FLOATING_MODEL = re.compile(r"['\"]([\w./:-]*(?:gpt|claude|gemini|mistral|command|llama|sonar)[\w.:-]*-latest)['\"]", re.I)
EVAL_DEP = re.compile(r"\b(deepeval|promptfoo|ragas|braintrust|inspect[-_]ai|openevals|autoevals)\b", re.I)
JS_CALL = re.compile(
    r"\.(?:chat\.completions|responses|messages)\.(?:create|stream)\s*\("
    r"|\b(?:generateText|streamText|generateObject|streamObject)\s*\(|\.generateContent(?:Stream)?\s*\(")


@dataclass
class Finding:
    where: str
    what: str
    level: str = FAIL


@dataclass
class Check:
    id: str
    title: str
    why: str
    fix: str
    blocker: bool = False
    status: str = PASS
    note: str = ""
    findings: list = field(default_factory=list)

    def settle(self):
        """Work the status out from the findings."""
        if self.findings:
            hard = any(f.level == FAIL for f in self.findings)
            self.status = FAIL if hard and self.blocker else WARN
        return self


@dataclass
class Source:
    path: str
    text: str
    is_ai: bool = False
    tree: object = None

    def line(self, n):
        lines = self.text.splitlines()
        return lines[n - 1] if 0 < n <= len(lines) else ""

    def lineno(self, offset):
        return self.text.count("\n", 0, offset) + 1

    def ignored(self, n):
        return IGNORE_MARK in self.line(n)


# ---------------------------------------------------------------- reading files

def load(root: Path):
    sources = []
    for base, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            p = Path(base) / name
            if p.is_symlink() or (p.suffix.lower() not in TEXT_EXT and not name.startswith(".env")):
                continue
            try:
                if p.stat().st_size > MAX_BYTES:
                    continue
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            src = Source(p.relative_to(root).as_posix(), text)
            if p.suffix.lower() in CODE_EXT:
                src.is_ai = bool(AI_IMPORT.search(text))
                if p.suffix == ".py":
                    try:
                        src.tree = ast.parse(text)
                    except (SyntaxError, ValueError):
                        src.tree = None
            sources.append(src)
    return sources


def is_code(s):
    return Path(s.path).suffix.lower() in CODE_EXT


def is_test(path):
    parts = Path(path).parts
    name = parts[-1].lower()
    return any(p.lower() in {"test", "tests", "__tests__"} for p in parts[:-1]) or \
        name.startswith("test_") or bool(re.search(r"(_test\.py|\.(test|spec)\.[jt]sx?)$", name))


def is_eval(path):
    parts = [p.lower() for p in Path(path).parts]
    return any(p in {"eval", "evals", "evaluations"} for p in parts[:-1]) or \
        bool(re.match(r"(evals?|promptfooconfig)([._-].*)?\.\w+$|.*[._-]evals?\.\w+$", parts[-1]))


# ---------------------------------------------------------------- Python helpers

def words(name):
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return {w for w in re.split(r"[^a-z0-9]+", spaced.lower()) if w}


def dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def sensitive(name):
    """True for user_message or prompt, not for a bare `message`, which is usually an error."""
    return name.lower() != "message" and bool(words(name) & SENSITIVE)


def names_in(node):
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            yield n.id
        elif isinstance(n, ast.Attribute):
            yield n.attr


def is_llm_call(node):
    if not isinstance(node, ast.Call):
        return False
    d = dotted(node.func)
    if re.search(r"(chat\.completions\.(create|parse|stream)|generate_content(_stream)?)$", d):
        return True
    if d in {"litellm.completion", "litellm.acompletion"}:
        return True
    kwargs = {k.arg for k in node.keywords}
    return bool(re.search(r"(messages|responses)\.(create|stream|parse)$", d)) and "model" in kwargs


def llm_calls(src):
    return [n for n in ast.walk(src.tree) if is_llm_call(n)] if src.tree else []


def dynamic_parts(node):
    """Expressions that get pasted into a string, or [] if the string is fixed."""
    if isinstance(node, ast.JoinedStr):
        return [v.value for v in node.values if isinstance(v, ast.FormattedValue)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        out = []
        for side in (node.left, node.right):
            if isinstance(side, ast.Constant):
                continue
            nested = dynamic_parts(side)
            out += nested or [side]
        return out
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        return list(node.args) + [k.value for k in node.keywords]
    return []


def untrusted_names(node):
    hits = []
    for part in dynamic_parts(node):
        for name in names_in(part):
            if not name.isupper() and words(name) & UNTRUSTED:
                hits.append(name)
    return hits


def js_block(text, start, limit=3000):
    """Text of a call from its opening bracket to the matching close."""
    i = text.find("(", start)
    depth = 0
    for j in range(i, min(len(text), i + limit)):
        depth += {"(": 1, ")": -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
    return text[i:i + limit]


# ---------------------------------------------------------------- the eleven checks

def check_evals(sources):
    c = Check("evals", "Evals exist", "Without evals you cannot tell whether a prompt or model change made things worse.",
              "Add 20 real examples with expected results and run them before each release.", blocker=True)
    found = [s.path for s in sources if is_eval(s.path)]
    deps = [s.path for s in sources if not is_code(s) and EVAL_DEP.search(s.text)]
    if found or deps:
        c.note = "Found " + (found or deps)[0] + ". launch-gate does not judge how good the evals are."
    else:
        c.findings.append(Finding("repo", "No eval files or eval tools found"))
    return c.settle()


def check_injection(sources):
    c = Check("injection", "Untrusted text stays out of the system prompt",
              "Text from a user or document can carry instructions. In the system prompt, the model gives it extra weight.",
              "Keep the system prompt fixed. Send outside text as a user message, clearly marked as data.", blocker=True)
    for s in sources:
        if s.tree:
            assigned = {}
            for n in ast.walk(s.tree):
                if isinstance(n, ast.Assign):
                    for t in n.targets:
                        if isinstance(t, ast.Name):
                            assigned.setdefault(t.id, []).append(n.value)

            def inspect(value):
                options = assigned.get(value.id, []) if isinstance(value, ast.Name) else [value]
                for v in options:
                    hits = untrusted_names(v)
                    if hits and not s.ignored(v.lineno):
                        c.findings.append(Finding(f"{s.path}:{v.lineno}", f"`{hits[0]}` is pasted into the system prompt"))

            for n in ast.walk(s.tree):
                if isinstance(n, ast.Dict):
                    d = {k.value: v for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant)}
                    role = d.get("role")
                    if isinstance(role, ast.Constant) and role.value in {"system", "developer"} and "content" in d:
                        inspect(d["content"])
                elif is_llm_call(n):
                    for k in n.keywords:
                        if k.arg in {"system", "instructions"}:
                            inspect(k.value)
        elif is_code(s) and s.is_ai:
            # system: `...`, or system: name, where name = `...`
            text = s.text
            fixed = {m.group(1): m for m in re.finditer(r"(?:const|let|var)\s+(\w+)\s*=\s*`([^`]*)`", text)}
            for m in re.finditer(r"\b(?:system|instructions):\s*(\w+)|role:\s*['\"](?:system|developer)['\"]\s*,\s*content:\s*(\w+)", text):
                made = fixed.get(m.group(1) or m.group(2))
                if made:
                    exprs = " ".join(re.findall(r"\$\{([^}]*)\}", made.group(2)))
                    hit = next((w for w in re.findall(r"[A-Za-z_]\w*", exprs) if words(w) & UNTRUSTED), None)
                    line = s.lineno(made.start())
                    if hit and not s.ignored(line):
                        c.findings.append(Finding(f"{s.path}:{line}", f"`{hit}` is pasted into the system prompt"))
            pattern = r"role:\s*['\"](?:system|developer)['\"]\s*,\s*content:\s*`([^`]*)`|\b(?:system|instructions):\s*`([^`]*)`"
            for m in re.finditer(pattern, s.text):
                body = m.group(1) or m.group(2) or ""
                for expr in re.findall(r"\$\{([^}]*)\}", body):
                    hit = next((w for w in re.findall(r"[A-Za-z_]\w*", expr) if words(w) & UNTRUSTED), None)
                    line = s.lineno(m.start())
                    if hit and not s.ignored(line):
                        c.findings.append(Finding(f"{s.path}:{line}", f"`{hit}` is pasted into the system prompt"))
                        break
    c.findings = list({(f.where, f.what): f for f in c.findings}.values())
    return c.settle()


def check_output(sources):
    c = Check("output", "Model output is never executed",
              "If model output reaches a shell, eval or raw HTML, a prompt injection becomes code execution.",
              "Parse output into a fixed schema and choose from an allowlist of actions.", blocker=True)
    for s in sources:
        if s.tree:
            calls = llm_calls(s)
            if not calls and not s.is_ai:
                continue
            tainted = set()
            for _ in range(4):  # a few passes is enough to follow a -> b -> c
                for n in ast.walk(s.tree):
                    if isinstance(n, ast.Assign):
                        dirty = any(is_llm_call(x) for x in ast.walk(n.value)) or \
                            any(isinstance(x, ast.Name) and x.id in tainted for x in ast.walk(n.value))
                        if dirty:
                            tainted |= {t.id for t in n.targets if isinstance(t, ast.Name)}
            for n in ast.walk(s.tree):
                if not isinstance(n, ast.Call) or not n.args or s.ignored(n.lineno):
                    continue
                d = dotted(n.func)
                shell = any(k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True for k in n.keywords)
                sink = d in {"eval", "exec", "os.system", "os.popen"} or (d.startswith("subprocess.") and shell)
                if not sink or isinstance(n.args[0], ast.Constant):
                    continue
                direct = any(is_llm_call(x) or (isinstance(x, ast.Name) and x.id in tainted) for x in ast.walk(n.args[0]))
                if direct:
                    c.findings.append(Finding(f"{s.path}:{n.lineno}", f"Model output reaches `{d}`"))
                else:
                    c.findings.append(Finding(f"{s.path}:{n.lineno}", f"`{d}` runs a dynamic value in a file that calls a model", WARN))
        elif is_code(s) and s.is_ai:
            for m in re.finditer(r"dangerouslySetInnerHTML|\.innerHTML\s*=|(?<![\w.])eval\s*\(|\bnew Function\s*\(", s.text):
                line = s.lineno(m.start())
                if not s.ignored(line):
                    c.findings.append(Finding(f"{s.path}:{line}", f"`{m.group(0).strip(' (=')}` in a file that calls a model", WARN))
    return c.settle()


def check_secrets(sources):
    c = Check("secrets", "No keys in the code", "A leaked model key can be used by anyone, and you pay the bill.",
              "Revoke the key now, then load it from the environment or a secret manager.", blocker=True)
    for s in sources:
        for label, rx in SECRETS:
            for m in rx.finditer(s.text):
                line = s.lineno(m.start())
                if not s.ignored(line):
                    c.findings.append(Finding(f"{s.path}:{line}", f"{label} starting `{m.group(0)[:7]}...`"))
    return c.settle()


def check_logging(sources):
    c = Check("logging", "Prompts and replies are not logged raw",
              "People type personal data into AI features. Raw logs keep it.",
              "Log ids, token counts and outcomes. Redact text before it is stored.")
    for s in sources:
        if not s.is_ai:
            continue
        if s.tree:
            for n in ast.walk(s.tree):
                if isinstance(n, ast.Call) and re.search(r"(^|\.)(logging|logger|log)\.(debug|info|warning|error|exception)$", dotted(n.func)):
                    hit = next((x for a in n.args for x in names_in(a) if sensitive(x)), None)
                    if hit and not s.ignored(n.lineno):
                        c.findings.append(Finding(f"{s.path}:{n.lineno}", f"`{hit}` is written to the log", WARN))
        elif is_code(s):
            for m in re.finditer(r"(?:console|logger|log)\.(?:log|info|debug|error|warn)\(([^)\n]*)", s.text):
                bare = re.sub(r"'[^']*'|\"[^\"]*\"", "", m.group(1))
                hit = next((w for w in re.findall(r"[A-Za-z_]\w*", bare) if sensitive(w)), None)
                line = s.lineno(m.start())
                if hit and not s.ignored(line):
                    c.findings.append(Finding(f"{s.path}:{line}", f"`{hit}` is written to the log", WARN))
    return c.settle()


def check_cap(sources):
    c = Check("cost-cap", "Every model call has an output limit", "One runaway reply, multiplied by every user, is a surprise bill.",
              "Set a maximum output token count on every call.")
    for s in sources:
        for n in llm_calls(s):
            args = {k.arg for k in n.keywords}
            if None in args or args & (CAP_ARGS | OPAQUE_ARGS) or s.ignored(n.lineno):
                continue
            c.findings.append(Finding(f"{s.path}:{n.lineno}", "Model call with no output limit", WARN))
        if is_code(s) and not s.path.endswith(".py") and s.is_ai:
            for m in JS_CALL.finditer(s.text):
                line = s.lineno(m.start())
                block = js_block(s.text, m.start())
                if "{" in block and not CAP_TEXT.search(block) and not s.ignored(line):
                    c.findings.append(Finding(f"{s.path}:{line}", "Model call with no output limit", WARN))
    return c.settle()


def check_timeout(sources):
    c = Check("timeout", "Slow model calls time out", "Model providers have slow days. Without a timeout, your users wait too.",
              "Set a timeout on the client and decide what people see when it fires.")
    code = [s for s in sources if is_code(s) and s.is_ai]

    def has_timeout(s):
        if s.tree:
            return any(isinstance(n, ast.Call) and (is_llm_call(n) or AI_CLIENT.search(dotted(n.func)))
                       and any(k.arg in {"timeout", "request_timeout"} for k in n.keywords) for n in ast.walk(s.tree))
        return any(JS_TIMEOUT.search(js_block(s.text, m.start()))
                   for rx in (JS_CLIENT, JS_CALL) for m in rx.finditer(s.text))

    if code and not any(has_timeout(s) for s in code):
        c.findings.append(Finding(code[0].path, "No timeout found on any model client or call", WARN))
    return c.settle()


def check_model(sources):
    c = Check("model-pin", "Model version is pinned", "A `-latest` model can change under you, with no release on your side.",
              "Use a dated or fixed model name, and rerun evals before you change it.")
    for s in sources:
        for m in FLOATING_MODEL.finditer(s.text):
            line = s.lineno(m.start())
            if not s.ignored(line):
                c.findings.append(Finding(f"{s.path}:{line}", f"`{m.group(1)}` can change without notice", WARN))
    return c.settle()


def check_switch(sources):
    c = Check("kill-switch", "There is an off switch", "When an AI feature misbehaves, you need it off in minutes, not after a deploy.",
              "Put the feature behind a flag that someone on call can turn off.", blocker=True)
    hit = next(((s, m) for s in sources if is_code(s) for m in [KILL_SWITCH.search(s.text)] if m), None)
    if hit:
        c.note = f"Found `{hit[1].group(0)}` at {hit[0].path}:{hit[0].lineno(hit[1].start())}."
    else:
        c.findings.append(Finding("repo", "No feature flag or kill switch found"))
    return c.settle()


THRESHOLD = re.compile(r"(accura|quality|pass rate|success|eval|resol|correct|precision|recall)[^\n]{0,80}?\d+(?:\.\d+)?\s*%"
                       r"|\d+(?:\.\d+)?\s*%[^\n]{0,80}?(accura|quality|pass|success|eval|resol|correct|precision|recall)", re.I)
COST = re.compile(r"(cost|budget|spend)[^\n]{0,80}?(?:[$€£]\s?\d|\d+(?:\.\d+)?\s?(?:usd|aed|eur|cents?))"
                  r"|(?:[$€£]\s?\d[\d.,]*|\d+(?:\.\d+)?\s?(?:usd|aed|eur|cents?))[^\n]{0,60}?(per|cost|budget)", re.I)


def check_spec(spec):
    c = Check("spec", "The spec sets a quality bar and a cost limit", "If nobody wrote down the bar, launch day turns into an argument.",
              "Add a quality threshold and a cost limit, each with a number.")
    if not spec:
        c.findings.append(Finding("spec", "No spec found. Pass one with --spec", WARN))
        return c.settle()
    if not THRESHOLD.search(spec.text):
        c.findings.append(Finding(spec.path, "No quality threshold, such as \"90% of evals pass\"", WARN))
    if not COST.search(spec.text):
        c.findings.append(Finding(spec.path, "No cost limit, such as \"under $0.02 per chat\"", WARN))
    return c.settle()


# ---------------------------------------------------------------- the launch plan

UNDECIDED = re.compile(r"\b(?:tbd|tbc|todo|undecided|not (?:yet|decided|planned)|out of scope|later|phase 2|v2)\b|\b(?:we|there) (?:don't|do not|have no|have not|haven't|is no|are no)\b"
                       r"|^(?:no|none)\b|:\s*(?:none|n/a|\?+)\s*$|\?\s*$", re.I)
SKIP_HEAD = re.compile(r"non-?goals?|out of scope|not doing|later|open questions?|risks?\b|problem|background|pain points|market (?:opportunity|size|analysis)|competit", re.I)
SPREAD = re.compile(r"\b(?:launch(?:es|ed|ing)?|roll(?:s|ed|ing)?[ -]?out|announc\w+|promot\w+|market(?:ing)?|channels?|gtm|go-to-market|distribution|acquisition|invit(?:e|es|ing)"
                    r"|tell|e-?mail (?:all|our|every|each|the|existing|\d))\b", re.I)
CHANNEL = re.compile(r"\b(?:e-?mails?|newsletters?|in-app|in-product|banners?|app store|play store|marketplaces?|sales|account managers?|customer success|partners?|resellers?|seo|ads|advert\w*"
                     r"|social media|linkedin|instagram|tiktok|youtube|facebook|whatsapp|sms|webinars?|communit(?:y|ies)|forums?|referrals?|push notifications?|website|landing pages?|blog"
                     r"|product hunt|slack|events?|conferences?|influencers?|release notes|home ?page|help cent(?:er|re))\b", re.I)
TACTIC = re.compile(r"\b(?:onboarding (?:calls?|e-?mails?|sessions?|checklists?)|tutorials?|walk-?throughs?|demos?|training|webinars?|tooltips?|nudges?|reminders?|free trials?|trial|incentives?|discounts?|referrals?|champions?"
                    r"|on by default|product tour|quick[ -]?start|getting started|(?:example|sample|suggested|starter) (?:questions?|prompts?|chats?)|office hours|follow[ -]?ups?)\b", re.I)
USE = re.compile(r"\b(?:adopt\w*|activat\w*|active|usage|uptake|sign-?ups?|retention|retained|(?:wau|dau|mau)s?|opt(?:ed)?[ -]in|(?:use|uses|used|using|try|tries|tried) \w+"
                 r"|(?:success|goal|target|outcome|kpi)s?(?: metrics?)?\s*:|success metrics?|reduc\w+|cut|increase|grow|raise|lower|fewer|solved|answered|resolved|revenue|churn)\b(?=.*\d)|\d.*\b(?:adopt\w*|active"
                 r"|usage|sign-?ups?|retention|(?:use|uses|using|try) \w+|solved|answered|resolved|fewer|churn)\b", re.I)
NOT_USE = re.compile(r"\b(?:evals?|accura\w*|precision|recall|pass(?:es)?|latency|seconds?|ms|tokens?|uptime|time[ -]?outs?)\b|[$€£]\s?\d[\d.,]* (?:per|a)\b", re.I)


def plan_lines(text):
    """Each line of the spec with its heading in front, leaving out non-goals, risks and anything undecided."""
    heading, skip, out = "", None, []
    for raw in text.splitlines():
        l = re.sub(r"[*`]|\[[^\]]{3,}\](?!\()", "", raw).strip().lstrip("> ")
        h = re.match(r"(#+)\s+(.*)", l)
        if h:
            heading, depth = re.sub(r"^(?:(?:step|phase|part|section) )?\d+(?:\.\d+)*[.):]?\s+", "", h.group(2), flags=re.I), len(h.group(1))
            if skip is None or depth <= skip:
                skip = depth if SKIP_HEAD.search(heading) else None
        elif l and skip is None:
            l = re.sub(r"^(?:[-+•]|\d+[.)])\s+", "", l)
            if not UNDECIDED.search(l):
                out.append(f"{heading}: {l}")
    return out


def check_plan(spec):
    c = Check("launch-plan", "The spec has a launch plan", "Code that is ready and a launch that is ready are two things. This one is about people using it.",
              "Say how people will hear about it, what gets them to start, and the number that means it worked.")
    if not spec:
        c.findings.append(Finding("spec", "No spec found, so there is no launch plan to check", WARN))
        return c.settle()
    lines = plan_lines(spec.text)
    if not any(SPREAD.search(l) and CHANNEL.search(l) for l in lines):
        c.findings.append(Finding(spec.path, "Nothing on how people will hear about it, such as \"email every customer\"", WARN))
    if not any(TACTIC.search(l) for l in lines):
        c.findings.append(Finding(spec.path, "Nothing that gets people to start, such as a demo or example questions", WARN))
    if not any(USE.search(l) and not NOT_USE.search(l) for l in lines):
        c.findings.append(Finding(spec.path, "No success number, such as \"30% of customers use it within 8 weeks\"", WARN))
    return c.settle()


# ---------------------------------------------------------------- spec vs code

NEGATED = re.compile(r"\b(no|not|without|out of scope|won't|will not|later|phase 2|v2|future)\b", re.I)
PROMISES = [
    ("Evals", re.compile(r"\bevals?\b|evaluation set|golden set", re.I), "evals"),
    ("Off switch", re.compile(r"kill[- ]?switch|feature flag|turn(ed)? (it )?off|roll ?back", re.I), "kill-switch"),
    ("Output limit", re.compile(r"token (limit|cap)|max(imum)? tokens|output limit", re.I), "cost-cap"),
    ("Timeout", re.compile(r"\btime ?-?outs?\b", re.I), "timeout"),
    ("No personal data in logs", re.compile(r"(redact|never log|not log|don't log|no (personal data|pii) in)", re.I), "logging"),
]
HUMAN = re.compile(r"human (review|approval|hand-?off|in the loop)|hand(ed)? ?(off|over) to (a )?(human|person|agent)|escalat", re.I)
HUMAN_CODE = re.compile(r"escalat|hand_?off|handoff|human|approval|approve", re.I)


def compare_spec(spec, checks, sources):
    """Promises made in the spec, each marked kept or broken by the code."""
    if not spec:
        return []
    rows = []
    by_id = {c.id: c for c in checks}
    lines = spec.text.splitlines()

    def first(rx, allow_negated=False):
        for i, l in enumerate(lines, 1):
            if rx.search(l) and (allow_negated or not NEGATED.search(l)):
                return i, l.strip().lstrip("-*#> ").strip()
        return None

    for label, rx, cid in PROMISES:
        hit = first(rx, allow_negated=cid == "logging")
        if hit:
            rows.append({"promise": label, "spec": f"{spec.path}:{hit[0]}", "quote": hit[1],
                         "kept": by_id[cid].status == PASS})
    hit = first(HUMAN)
    if hit:
        kept = any(HUMAN_CODE.search(s.text) for s in sources if is_code(s) and not is_test(s.path))
        rows.append({"promise": "Human handoff", "spec": f"{spec.path}:{hit[0]}", "quote": hit[1], "kept": kept})
    return rows


# ---------------------------------------------------------------- running it

def find_spec(root):
    for folder in (root, root / "docs", root / "specs"):
        if folder.is_dir():
            for p in sorted(folder.iterdir()):
                if p.is_file() and SPEC_NAMES.match(p.name):
                    return p
    return None


def audit(root, spec_path=None):
    root = Path(root).resolve()
    sources = load(root)
    spec_path = Path(spec_path) if spec_path else find_spec(root)
    spec = None
    if spec_path:
        spec = Source(spec_path.name, spec_path.read_text(encoding="utf-8", errors="replace"))
    live = [s for s in sources if not is_test(s.path) and not is_eval(s.path)]
    result = {"project": root.name, "files": len(sources), "checks": [], "promises": []}
    if not any(s.is_ai or llm_calls(s) for s in live):
        result["verdict"] = NOTHING
        return result
    checks = [
        check_evals(sources), check_injection(live), check_output(live), check_secrets(sources), check_switch(live),
        check_logging(live), check_cap(live), check_timeout(live), check_model(live), check_spec(spec), check_plan(spec),
    ]
    promises = compare_spec(spec, checks, live)
    if any(c.status == FAIL for c in checks):
        verdict = NO_GO
    elif any(c.status == WARN for c in checks) or any(not p["kept"] for p in promises):
        verdict = FIX
    else:
        verdict = GO
    result.update(verdict=verdict, checks=checks, promises=promises)
    return result


DISCLAIMER = "Static checks only. A GO means these checks found nothing, not that the feature is safe or that people will want it."


def summary(r):
    n = lambda st: sum(c.status == st for c in r["checks"])
    broken = sum(not p["kept"] for p in r["promises"])
    text = f"{n(FAIL)} blocking, {n(WARN)} to fix, {n(PASS)} passed"
    return text + (f", {broken} broken spec promise{'s' if broken != 1 else ''}" if r["promises"] else "")


def to_text(r, limit=5):
    out = ["", f"  launch-gate  {r['project']}", "", f"  VERDICT: {r['verdict']}"]
    if not r["checks"]:
        return "\n".join(out + ["  No AI provider SDK or model call was found here.", ""])
    out += [f"  {summary(r)}", ""]
    for c in r["checks"]:
        out.append(f"  {c.status:<5} {c.title}")
        for f in c.findings[:limit]:
            out.append(f"          {f.where}  {f.what}")
        if len(c.findings) > limit:
            out.append(f"          and {len(c.findings) - limit} more")
        if c.findings:
            out.append(f"          Fix: {c.fix}")
    if r["promises"]:
        out += ["", "  SPEC vs CODE"]
        for p in r["promises"]:
            out.append(f"  {'kept' if p['kept'] else 'BROKEN':<7} {p['promise']}  ({p['spec']})")
    return "\n".join(out + ["", f"  {DISCLAIMER}", ""])


def cell(s):
    return s.replace("|", "\\|")


def to_md(r):
    out = [f"# Launch scorecard: {r['project']}", "", f"**Verdict: {r['verdict']}**"]
    if not r["checks"]:
        return "\n".join(out + ["", "No AI provider SDK or model call was found here.", ""])
    out += ["", summary(r) + ".", "", "| Result | Check | Evidence |", "| --- | --- | --- |"]
    for c in r["checks"]:
        ev = "<br>".join(f"`{f.where}` {f.what}" for f in c.findings[:5]) or c.note or "Nothing found"
        if len(c.findings) > 5:
            ev += f"<br>and {len(c.findings) - 5} more"
        out.append(f"| {c.status} | {c.title} | {cell(ev)} |")
    if r["promises"]:
        out += ["", "## Spec vs code", "", "| Promise | In the spec | In the code |", "| --- | --- | --- |"]
        for p in r["promises"]:
            out.append(f"| {p['promise']} | `{p['spec']}` {cell(p['quote'])} | {'Kept' if p['kept'] else '**Broken**'} |")
    todo = [c for c in r["checks"] if c.status in (FAIL, WARN)]
    if todo:
        out += ["", "## What to fix, in order", ""]
        todo.sort(key=lambda c: c.status != FAIL)
        out += [f"{i}. **{c.title}.** {c.fix} {c.why}" for i, c in enumerate(todo, 1)]
    return "\n".join(out + ["", f"_{DISCLAIMER}_", ""])


def to_json(r):
    data = dict(r, version=__version__)
    data["checks"] = [
        {"id": c.id, "title": c.title, "status": c.status, "blocker": c.blocker, "note": c.note, "fix": c.fix,
         "findings": [vars(f) for f in c.findings]} for c in r["checks"]]
    return json.dumps(data, indent=2)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="launch-gate", description="Is this AI feature ready to ship? Prints a go / no-go scorecard.")
    ap.add_argument("path", nargs="?", default=".", help="folder to check (default: here)")
    ap.add_argument("--spec", help="product spec in Markdown (default: finds PRD.md or SPEC.md)")
    ap.add_argument("--format", choices=["text", "md", "json"], default="text")
    ap.add_argument("--output", help="write the scorecard to this file instead of the screen")
    ap.add_argument("--strict", action="store_true", help="also exit 1 on GO WITH FIXES")
    ap.add_argument("--version", action="version", version=f"launch-gate {__version__}")
    a = ap.parse_args(argv)
    if not Path(a.path).is_dir():
        ap.error(f"not a folder: {a.path}")
    if a.spec and not Path(a.spec).is_file():
        ap.error(f"spec not found: {a.spec}")
    r = audit(a.path, a.spec)
    text = {"text": to_text, "md": to_md, "json": to_json}[a.format](r)
    if a.output:
        Path(a.output).write_text(text, encoding="utf-8")
        print(f"{r['verdict']}: wrote {a.output}")
    else:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(errors="replace")
        print(text)
    return 1 if r["verdict"] == NO_GO or (a.strict and r["verdict"] == FIX) else 0


if __name__ == "__main__":
    sys.exit(main())
