# Credits and scope

The [MIT license](LICENSE) covers original Nachtwache code, including the
[local audit collector](plugin/nachtwache-audit/README.md). The demo uses
seeded tickets, logs and services. No employer or customer data is needed.

## Included material

- The local [gateway launcher](recipe/gateway-up.sh) adapts deployment
  material from [OpenShell v0.1.13](https://github.com/ai-openshell/openshell/tree/v0.1.13/deploy/docker)
  for this project’s paths, loopback ports, Docker driver, ownership labels
  and pinned **0.1.12** images. NVIDIA’s [copyright and Apache 2.0 license](LICENSES/openshell-Apache-2.0.txt)
  apply to the adapted material.
- The [interactive walkthrough](docs/night-shift.html) adapts stage styles
  from Zara Zhang’s [Frontend Slides](https://github.com/zarazhangrui/frontend-slides).
  Its MIT notice is retained in the HTML. The bundled fonts
  [Bricolage Grotesque](docs/art/bricolage-OFL.txt) and
  [Instrument Sans](docs/art/instrument-OFL.txt) keep their SIL Open Font
  License notices.
- The artwork and editorial materials are separate from the software
  license. The walkthrough uses AI-generated dawn and night artwork.
  The cover, diagrams and illustrations were composed programmatically.
  Production used Python, Pillow, FontTools, Adwaita Mono and FFmpeg.
  The contest video combines two terminal recordings with animations drawn
  from the records of the recorded runs. Claude wrote the code that draws it
  and the code that makes its music.
  One redacted [control transcript](docs/control.txt) and two complete live
  shifts ([22 December](docs/runs.md#approved-shift-on-22-december) and
  [23 December](docs/runs.md#a-whole-shift-with-claude-on-23-december)) are
  public. The other terminal recordings and earlier evidence packs remain private.

## Runtime and assistance

[OpenClaw](https://github.com/openclaw/openclaw) and its OpenShell sandbox
plugin route the live workflow. [NVIDIA OpenShell 0.1.12](https://github.com/ai-openshell/openshell/releases/tag/v0.1.12)
supplies the gateway, supervisor, sandbox runtime, CLI and policy prover.
The sandbox image builds from Ubuntu 24.04. These tools and images are
distributed separately by their respective projects.

The canary and ticket turns with a real model used [Qwen3 1.7B](https://huggingface.co/Qwen/Qwen3-1.7B)
through [llama.cpp](https://github.com/ggml-org/llama.cpp) on the same laptop.
Neither is part of this repository.

The scripted provider runs locally. The optional model-driven path uses
the Anthropic API through OpenClaw’s embedded runtime and incurs provider
charges. Claude Sonnet 5.5 was the operator in one recorded shift. No paid service is required for the synthetic rehearsal.

Claude Opus 5.6 reviewed the release independently, fixed the approval
codes and added the routing check, the faster inbox, the uncut control
clip and the canary. Claude Opus 5.5 and Claude Fable 5.2 assisted with design, reviews, code,
documentation and the earlier terminal recording. OpenAI Codex assisted
with implementation, testing, writing and review. Claude
Opus 5.5 and Gemini 4 Neon via Antigravity reviewed selected code,
reports, captions and draft text. Grok 4.7 reviewed the operator guard
and synthetic tests. None of these reviews ran the shift.
OpenAI image generation contributed artwork. Design work used Diagram
Design, Frontend Slides, Impeccable, Taste Skill and Hallmark.
