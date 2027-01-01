# launch-gate

**Your spec says the AI feature has an off switch, a timeout and evals. Does the code?**

launch-gate reads your product spec and your code, then prints a one-page go or no-go scorecard. Every problem points to the file it came from, with a line number where there is one.

**[Try it in your browser](https://jaybaner.github.io/launch-gate/)**. Nothing to install: paste a link to a public GitHub project, choose a folder, or paste your spec and code. Or run it yourself:

```
uvx --from git+https://github.com/jaybaner/launch-gate launch-gate .
```

![launch-gate giving a made-up support bot a NO-GO verdict](docs/demo.svg)

It makes no model calls, sends your code nowhere and has no dependencies. The web page runs this same Python file inside your browser.

## Install (optional)

Run it once with [uv](https://docs.astral.sh/uv/), as above, or install it:

```
pipx install git+https://github.com/jaybaner/launch-gate
```

Add it to your coding agent as a skill, then ask "is this ready to launch?":

```
npx skills add jaybaner/launch-gate
```

The skill runs the same checks, opens each finding to rule out false alarms, and looks for problems a static check cannot see.

## Spec vs code

Write your spec in plain Markdown and name it `PRD.md` or `SPEC.md`. launch-gate looks for promises in it and checks the code for each one:

| If the spec mentions | launch-gate looks for |
| --- | --- |
| Evals | Eval files or a known eval tool |
| Kill switch, feature flag, rollback | A flag in the code |
| Token limit | A limit on every model call |
| Timeout | A timeout on the model client or call |
| Not logging personal data | Prompts or messages written to logs |
| Human handoff or escalation | Any handoff code |

## The eleven checks

| Check | If it fails |
| --- | --- |
| Evals exist | Blocks |
| Untrusted text stays out of the system prompt | Blocks |
| Model output is never executed | Blocks |
| No keys in the code | Blocks |
| There is an off switch | Blocks |
| Prompts and replies are not logged raw | Fix |
| Every model call has an output limit | Fix |
| Slow model calls time out | Fix |
| Model version is pinned | Fix |
| The spec sets a quality bar and a cost limit | Fix |
| The spec has a launch plan: how people hear about it, what gets them to start, and a success number | Fix |

One blocking failure means **NO-GO**. Anything else to fix, or a broken promise, means **GO WITH FIXES**.

## Use it in CI

```yaml
- uses: actions/checkout@v4
- uses: actions/setup-python@v5
  with:
    python-version: "3.13"
- run: pipx run --spec git+https://github.com/jaybaner/launch-gate launch-gate .
```

It exits with 1 on NO-GO. Add `--strict` to fail on GO WITH FIXES too.

## Options

```
launch-gate [folder] [--spec FILE] [--format text|md|json] [--output FILE] [--strict]
```

To accept a finding, put `launch-gate: ignore` in a comment on that line.

## Examples

[`examples/support-bot`](examples/support-bot) is a made-up bot that breaks all five promises in its own spec ([scorecard](examples/support-bot/SCORECARD.md)). [`examples/support-bot-fixed`](examples/support-bot-fixed) is the same bot, repaired.

## What it cannot do

- **A GO is not proof of safety.** It means these eleven checks found nothing.
- It matches patterns, so it will miss things and sometimes raise false alarms.
- It sees that evals, off switches and a launch plan exist, not whether they are any good.
- It does not ask who pays or whether customers care. [prd-roast](https://jaybaner.github.io/ai-pm-tools/prd-roast/) does.
- It follows data within one file, not across files.
- Python gets the deepest checks. JavaScript and TypeScript get simpler ones.
- It is strict about demos. Sample apps rarely have evals or an off switch, so expect a NO-GO.

## Other tools

For a deeper security scan, look at [SecureAI-Scan](https://genai.owasp.org/solution/secureai-scan/). For a fuller release gate for AI agents, with regression checks and eval runs, look at [release-gate](https://pypi.org/project/release-gate/). launch-gate is the small one that starts from the product spec.

## Also by me

[prd-roast](https://jaybaner.github.io/ai-pm-tools/prd-roast/) grades your product spec. [better-or-lucky](https://jaybaner.github.io/ai-pm-tools/better-or-lucky/) says whether a new prompt really beat the old one. Both run in your browser.

## Contributing

False alarms are the most useful bug reports. Open an issue with the smallest snippet that shows one.

```
python -m unittest discover -s tests
```

Made by [Jay Banerjee](https://www.linkedin.com/in/jaybanerjee1/), an AI product manager and former Microsoft SDET. MIT licensed.
