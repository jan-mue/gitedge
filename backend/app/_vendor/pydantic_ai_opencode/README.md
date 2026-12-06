# pydantic-ai-opencode

Pydantic AI providers and a model factory for [OpenCode Zen](https://opencode.ai/docs/zen/) and [OpenCode Go](https://opencode.ai/docs/go/).

OpenCode exposes multiple model families through one gateway per service, but those families use different wire formats. This package chooses the right Pydantic AI model class and provider for each OpenCode model id.

## Install

```bash
pip install pydantic-ai-opencode
```

or from this checkout:

```bash
uv sync
```

## Authentication

Set an API key:

```bash
export OPENCODE_API_KEY="..."
```

or log in with the OpenCode CLI:

```bash
opencode auth login
```

The library checks `OPENCODE_API_KEY` first, then the matching entry in
`~/.local/share/opencode/auth.json`, for example:

```json
{
  "opencode-go": {
    "type": "api",
    "key": "..."
  }
}
```

## Quick Start

```python
from pydantic_ai import Agent
from pydantic_ai_opencode import opencode_model

model = await opencode_model("opencode-go/glm-5.4")
agent = Agent(model, instructions="You are concise and helpful.")

result = await agent.run("Explain Pydantic AI in one sentence.")
print(result.output)
```

## Model Factory

Use `opencode_model()` with OpenCode model ids. The model catalog is fetched
from the public inference endpoints on demand:

```python
from pydantic_ai_opencode import opencode_model

model = await opencode_model("opencode/gpt-5.5")
model = await opencode_model("opencode/claude-opus-4-7")
model = await opencode_model("opencode/gemini-4-carbon")
model = await opencode_model("opencode-go/glm-5.4")
model = await opencode_model("opencode-go/minimax-m4")
```

You can pass an explicit API key, a custom OpenCode auth file, Pydantic AI model settings, a profile override, or a shared `httpx2.AsyncClient`:

```python
from httpx2 import AsyncClient
from pydantic_ai_opencode import opencode_model

client = AsyncClient(timeout=30)
model = await opencode_model(
    "opencode-go/qwen3.8-max",
    api_key="...",
    http_client=client,
)
```

## Direct Providers

Use provider classes directly when you need to build the Pydantic AI model yourself or provide a custom SDK client:

```python
from pydantic_ai import Agent
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai_opencode import OpenCodeGoProvider

model = OpenAIChatModel(
    "glm-5.4",
    provider=OpenCodeGoProvider(api_key="..."),
)
agent = Agent(model)
```

Public providers:

- `OpenCodeZenProvider`: Zen OpenAI client for GPT Responses and chat models
- `OpenCodeZenAnthropicProvider`: Zen Anthropic client for Claude models
- `OpenCodeZenGoogleProvider`: Zen Google client for Gemini models
- `OpenCodeGoProvider`: Go OpenAI client for chat models
- `OpenCodeGoAnthropicProvider`: Go Anthropic client for MiniMax messages models

## Routing

The factory reads each model's `recommended_api` from the catalog it serves and
selects the matching wire format:

- `chat-completions`: `OpenAIChatModel`
- `messages`: `AnthropicModel`
- `responses`: `OpenAIResponsesModel`
- `interactions` or `generate-content`: `GoogleModel`

List available models:

```python
from pydantic_ai_opencode import list_models

print(await list_models("opencode-go"))
```

## Development

```bash
uv sync --extra dev
uv run ruff format .
uv run ruff check .
uv run ty check
uv run pytest
uv build
```
