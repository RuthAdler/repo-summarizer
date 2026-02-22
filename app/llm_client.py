"""
LLM client for repository summarization.

Uses the Nebius Token Factory API (OpenAI-compatible).
The API key is read from the NEBIUS_API_KEY environment variable.

Model choice: meta-llama/Meta-Llama-3.1-70B-Instruct
Reason: Strong instruction-following, large context window (128k tokens),
excellent at structured output, and efficient enough for this task.
"""

import os
import json
import logging
import httpx
from app.models import SummarizeResponse

logger = logging.getLogger(__name__)

NEBIUS_API_KEY = os.getenv("NEBIUS_API_KEY")
NEBIUS_API_BASE = "https://api.tokenfactory.nebius.com/v1"
MODEL = "meta-llama/Llama-3.3-70B-Instruct"

SYSTEM_PROMPT = """You are a senior software engineer tasked with analyzing GitHub repositories.
You will be given a directory tree and key file contents from a repository.
Your job is to produce a concise, accurate, and useful summary of the project.

Always respond with valid JSON only — no markdown, no explanation outside the JSON.
The JSON must have exactly these three fields:
- "summary": A clear, human-readable description of what the project does. 2-4 sentences. Be specific — mention the project name, its purpose, and who might use it.
- "technologies": A JSON array of strings listing the main languages, frameworks, libraries, and tools used. Be specific (e.g. "FastAPI" not just "Python web framework").
- "structure": A brief description of how the codebase is organized. 2-3 sentences. Mention key directories and what they contain.

Focus on accuracy. If you are unsure, say so rather than guessing."""

USER_PROMPT_TEMPLATE = """Please analyze this GitHub repository and return a JSON summary.

Repository: {repo_name}

## Directory Tree
```
{directory_tree}
```

## Key File Contents

{file_contents}

---

Return only valid JSON with fields: summary, technologies, structure."""


def _build_user_prompt(repo_name: str, directory_tree: str, file_contents: dict[str, str]) -> str:
    """Format the file contents into a readable block for the prompt."""
    contents_str = ""
    for path, content in file_contents.items():
        contents_str += f"\n### {path}\n```\n{content}\n```\n"

    return USER_PROMPT_TEMPLATE.format(
        repo_name=repo_name,
        directory_tree=directory_tree,
        file_contents=contents_str,
    )


async def call_llm(
    repo_name: str,
    directory_tree: str,
    file_contents: dict[str, str],
) -> SummarizeResponse:
    """
    Call the Nebius LLM API and parse the structured JSON response.
    """
    if not NEBIUS_API_KEY:
        raise EnvironmentError("NEBIUS_API_KEY environment variable is not set")

    user_prompt = _build_user_prompt(repo_name, directory_tree, file_contents)
    logger.info(f"Prompt size: ~{len(user_prompt) // 4} tokens")

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(
            f"{NEBIUS_API_BASE}/chat/completions",
            headers={
                "Authorization": f"Bearer {NEBIUS_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": MODEL,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.2,  # Low temperature for factual, consistent output
                "max_tokens": 1024,
                "response_format": {"type": "json_object"},  # Force JSON output
            },
        )

    if resp.status_code == 401:
        raise EnvironmentError("Invalid NEBIUS_API_KEY")
    if resp.status_code == 429:
        raise RuntimeError("LLM API rate limit exceeded. Please try again later.")
    resp.raise_for_status()

    response_data = resp.json()
    raw_content = response_data["choices"][0]["message"]["content"]

    logger.info(f"LLM response received ({len(raw_content)} chars)")

    # Parse and validate
    try:
        parsed = json.loads(raw_content)
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse LLM JSON response: {raw_content[:500]}")
        raise ValueError(f"LLM returned invalid JSON: {e}")

    # Validate required fields
    if not all(k in parsed for k in ("summary", "technologies", "structure")):
        raise ValueError(f"LLM response missing required fields. Got: {list(parsed.keys())}")

    # Normalize technologies to a list of strings
    technologies = parsed["technologies"]
    if isinstance(technologies, str):
        technologies = [t.strip() for t in technologies.split(",")]

    return SummarizeResponse(
        summary=parsed["summary"],
        technologies=technologies,
        structure=parsed["structure"],
    )
