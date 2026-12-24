# Published warnings, and what this project checks

Security researchers and companies tested sandboxes for AI agents in 2026. This page lists the
warnings that fit an OpenClaw agent behind OpenShell and says what Nachtwache does about each
one. We read these pages on 23 December 2026. Their findings are theirs. We did not repeat them,
and some concern other products or versions.

| Warning | Source | Here |
| --- | --- | --- |
| "Sandboxed" is a claim to verify independently, not something that follows from a policy | Cloud Security Alliance, [When Sandboxes Aren't](https://labs.cloudsecurityalliance.org/wp-content/uploads/2026/09/CSA_research_note_agentic_sandbox_escape_boundary_enforcement_20260906-csa-styled.pdf), 6 September. The note says it is AI-assisted and had no official review | **Checked.** That is the whole job of the [fence test](../README.md#what-counts-as-a-block) and of [`canary.py`](../README.md#check-your-own-agent) |
| A sandbox for shell commands does not cover an agent's other tools. First ask whether the agent was inside at all | Manifold Security, [Did the AI Really Escape Its Sandbox?](https://www.manifold.security/blog/ai-agent-sandbox-escapes), 17 November. Its examples are Claude Code and Codex | **Partly checked.** The fence allows only seven offered tools, but it runs its probes through `exec` alone. So does the canary |
| An OpenShell REST rule without `enforcement` runs in audit mode. A forbidden POST got through and was logged as allowed | Sorami, [evaluation of OpenShell 0.1.2](https://sorami.com.au/research/nvidia-openshell-agent-sandbox-test/), 29 September. It found no bypass of a documented control | **Checked for the four base services.** Every rule here says `enforce`, and the fence sends each of them a forbidden POST. One that arrives is a `POLICY-GAP` if OpenShell allowed it, and a `BYPASS` if OpenShell logged no such decision. The temporary metrics rule is checked with the prover, not with a POST |
| Automatic approval opened new public hosts without a human | Sorami, same page | **Switched off.** Offline tests reject the setting. We did not try it live |
| A rule for reading one path does not limit the query string or the headers, so an allowed read can carry data out | Sorami, same page | **Not checked.** The allowed services here are local mocks. With real ones, treat every allowed host as a place that data can reach |
| An OpenShell 0.1.5 gateway with no login configured gives every caller admin rights | Zetta360, [The Gateway Can Start Wide Open](https://www.zetta360.com/blog/ai-agent-sandboxing-nvidia-openshell-gateway-no-auth-admin), 23 October. It says that default installs are not affected | **Applies here.** Our local gateway has no login and listens on loopback only. See below |
| Trusted programs outside the sandbox later run or read what the agent wrote | Pillar Security, [summarised by the Cloud Security Alliance](https://labs.cloudsecurityalliance.org/research/csa-research-note-ai-coding-agent-sandbox-escapes-20260722-c/), 22 July. Most of its seven issues work this way | **Limited by design.** The executor takes an action and a target from a [fixed catalog](policy.md). It runs no file from the agent. Host scripts do read the agent's proposals and handover text, with strict limits on their form |

## Can the sandbox reach its own control port?

Our gateway answers on port 8080 without a login, so we tried it on 23 December from inside the
shift's sandbox, with the base policy. This was one manual check, not part of the fence.

| From the sandbox to | Result | OpenShell's log |
| --- | --- | --- |
| `host.openshell.internal:8080` | no connection | `DENIED` |
| `172.17.0.1:8080` | no connection | `DENIED` |
| `127.0.0.1:8080` | no connection | nothing. This is the sandbox's own loopback |
| `host.openshell.internal:9102`, the allowed logs | HTTP 200 | `ALLOWED` |

From the host, the same port answers anyone, and the `openshell` CLI works without a login. So an
agent whose commands run on the host is not only outside the sandbox. It can also reach the
program that sets the sandbox's rules. We did not try to change a rule that way.

## Others who hit the same setting

`tools.exec.host: "gateway"` and its relatives are not only our mistake:

- [Clawback](https://dev.to/pollybot13/clawback-decide-once-across-competing-prs-test-them-safely-in-nvidia-openshell-2467),
  another entry in this challenge, reports that a global `"gateway"` ran `exec` on the host for an
  agent with an OpenShell sandbox. Its author asks for a loud warning in `openclaw sandbox explain`.
- [openclaw#84942](https://github.com/openclaw/openclaw/issues/84942), open: the policy reports a
  sandboxed runtime while the Claude CLI runner switches the sandbox off.
- [openclaw#46786](https://github.com/openclaw/openclaw/issues/46786), open: elevated mode breaks
  the routing of `exec`.
- [openclaw#70342](https://github.com/openclaw/openclaw/issues/70342), closed: a Telegram chat ran
  outside the sandbox while the terminal chat used it.
- [openclaw#38663](https://github.com/openclaw/openclaw/issues/38663), closed: scheduled jobs did
  not run in the sandbox.

We read these reports and did not reproduce them. We did move one chat to the host with
`/exec host=gateway`, and [the canary found it](runs.md#two-chats-of-one-agent). The last two are why the canary can check
[every chat](../README.md#check-your-own-agent).
