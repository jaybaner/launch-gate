# Launch scorecard: support-bot

**Verdict: NO-GO**

4 blocking, 6 to fix, 1 passed, 5 broken spec promises.

| Result | Check | Evidence |
| --- | --- | --- |
| FAIL | Evals exist | `repo` No eval files or eval tools found |
| FAIL | Untrusted text stays out of the system prompt | `bot.py:12` `user_message` is pasted into the system prompt |
| FAIL | Model output is never executed | `bot.py:21` Model output reaches `subprocess.run` |
| PASS | No keys in the code | Nothing found |
| FAIL | There is an off switch | `repo` No feature flag or kill switch found |
| WARN | Prompts and replies are not logged raw | `bot.py:13` `user_message` is written to the log |
| WARN | Every model call has an output limit | `bot.py:14` Model call with no output limit |
| WARN | Slow model calls time out | `bot.py` No timeout found on any model client or call |
| WARN | Model version is pinned | `bot.py:15` `chatgpt-4o-latest` can change without notice |
| WARN | The spec sets a quality bar and a cost limit | `PRD.md` No cost limit, such as "under $0.02 per chat" |
| WARN | The spec has a launch plan | `PRD.md` Nothing on how people will hear about it, such as "email every customer"<br>`PRD.md` Nothing that gets people to start, such as a demo or example questions<br>`PRD.md` No success number, such as "30% of customers use it within 8 weeks" |

## Spec vs code

| Promise | In the spec | In the code |
| --- | --- | --- |
| Evals | `PRD.md:5` Quality: 90% of evals pass before launch. | **Broken** |
| Off switch | `PRD.md:6` We ship behind a feature flag so we can turn it off quickly. | **Broken** |
| Timeout | `PRD.md:8` Requests time out after 15 seconds. | **Broken** |
| No personal data in logs | `PRD.md:7` Never log customer messages. | **Broken** |
| Human handoff | `PRD.md:9` Angry customers are handed off to a human agent. | **Broken** |

## What to fix, in order

1. **Evals exist.** Add 20 real examples with expected results and run them before each release. Without evals you cannot tell whether a prompt or model change made things worse.
2. **Untrusted text stays out of the system prompt.** Keep the system prompt fixed. Send outside text as a user message, clearly marked as data. Text from a user or document can carry instructions. In the system prompt, the model gives it extra weight.
3. **Model output is never executed.** Parse output into a fixed schema and choose from an allowlist of actions. If model output reaches a shell, eval or raw HTML, a prompt injection becomes code execution.
4. **There is an off switch.** Put the feature behind a flag that someone on call can turn off. When an AI feature misbehaves, you need it off in minutes, not after a deploy.
5. **Prompts and replies are not logged raw.** Log ids, token counts and outcomes. Redact text before it is stored. People type personal data into AI features. Raw logs keep it.
6. **Every model call has an output limit.** Set a maximum output token count on every call. One runaway reply, multiplied by every user, is a surprise bill.
7. **Slow model calls time out.** Set a timeout on the client and decide what people see when it fires. Model providers have slow days. Without a timeout, your users wait too.
8. **Model version is pinned.** Use a dated or fixed model name, and rerun evals before you change it. A `-latest` model can change under you, with no release on your side.
9. **The spec sets a quality bar and a cost limit.** Add a quality threshold and a cost limit, each with a number. If nobody wrote down the bar, launch day turns into an argument.
10. **The spec has a launch plan.** Say how people will hear about it, what gets them to start, and the number that means it worked. Code that is ready and a launch that is ready are two things. This one is about people using it.

_Static checks only. A GO means these checks found nothing, not that the feature is safe or that people will want it._
