# Prompts

Every prompt the gateway can run lives here, one YAML file per prompt. They are code:
they go through pull request review, CI checks them, and the image ships exactly what
was merged. Nothing is typed into a vendor dashboard, and no prompt text is hard-coded
in Python.

## File format

| Key | Required | Meaning |
| --- | --- | --- |
| `name` | yes | Must match the file name (`summarize-ticket.yaml` → `summarize-ticket`). |
| `version` | yes | Whole number. **Bump it in the same PR as any change to the file.** |
| `route` | yes | Which gateway route (provider order) runs it. Must exist in the chart's routes. |
| `max_tokens` | yes | Output limit sent to the provider. |
| `messages` | yes | `role` (`system`, `user`, `assistant`) and `content`. |
| `variables` | if used | Every `{{ name }}` placeholder, and nothing else. |
| `temperature` | no | Sent only where the provider accepts it (not Anthropic API 2026-10-21, not OpenAI reasoning models). |
| `examples` | no | Sample variables. CI renders the prompt with each one. |
| `description` | no | One line for humans. |

Placeholders are `{{ name }}` only: no loops, no code, no filters. Values are inserted
once and never expanded again, so a user who types `{{ x }}` gets those characters.

## What CI checks (`scripts/check_prompts.py`)

1. Every file parses, its name matches the file, and declared variables match the
   placeholders exactly.
2. Every example renders.
3. A file changed in the PR has a higher `version` than on the base branch, and a new
   file starts at version 1.
4. Every prompt's `route` exists in the routes CI deploys (`charts/llm-gateway/ci/fakes-values.yaml`).
   Your own deployment may define fewer routes: the gateway then logs a warning at start,
   lists the prompt under `not_served` on `/v1/prompts`, and answers 404 when it is run.

## Seeing a change in production

Each trace carries `llm_gateway.prompt.name`, `llm_gateway.prompt.version` and
`llm_gateway.prompt.sha` (also as Langfuse trace metadata), so you can filter traces
and compare cost, latency and output before and after a version.
