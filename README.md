# GitHub Repository Summarizer

A FastAPI service that accepts a GitHub repository URL and returns a human-readable summary of the project: what it does, what technologies it uses, and how it's structured.

## Quick Start

### 1. Clone / unzip the project

```bash
cd repo-summarizer
```

### 2. Create a virtual environment and install dependencies

```bash
python -m venv .venv
source .venv/bin/activate        # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Set your API key

```bash
export NEBIUS_API_KEY=your_key_here
```

Optionally, set a GitHub token to avoid rate limits on large repos:

```bash
export GITHUB_TOKEN=your_github_token_here   # optional but recommended
```

### 4. Start the server

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### 5. Test it

```bash
curl -X POST http://localhost:8000/summarize \
  -H "Content-Type: application/json" \
  -d '{"github_url": "https://github.com/psf/requests"}'
```

---

## API Reference

### `POST /summarize`

**Request body:**
```json
{
  "github_url": "https://github.com/owner/repository"
}
```

**Success response:**
```json
{
  "summary": "Requests is a popular Python HTTP library...",
  "technologies": ["Python", "urllib3", "certifi", "charset-normalizer"],
  "structure": "The project follows a standard Python package layout..."
}
```

**Error response:**
```json
{
  "status": "error",
  "message": "Repository not found or is private"
}
```

---

## Design Decisions

### Model: `meta-llama/Meta-Llama-3.1-70B-Instruct`

Chosen for its 128k token context window, strong instruction-following, reliable JSON output mode, and good cost-to-quality ratio on Nebius. The 70B size gives noticeably better summaries than smaller models without the cost of a frontier model.

### How repository contents are handled

The core challenge is selecting the most signal-rich files from a potentially large repository and fitting them into the LLM's context window. The approach:

**1. Fetch with the GitHub REST API — no cloning**

The full file tree is fetched in a single API call (`/git/trees?recursive=1`). Only the files we decide to include are then downloaded individually. This avoids downloading gigabytes of irrelevant code.

**2. Block irrelevant files upfront**

A regex blocklist filters out files that are never useful: lock files (`yarn.lock`, `poetry.lock`), build output (`dist/`, `build/`), dependency directories (`node_modules/`, `vendor/`), binary and media files, and generated/minified code. These files contain no useful signal for understanding a project.

**3. Score remaining files by information value**

Each remaining file gets a priority score based on:
- **Filename/path pattern** — `README` scores highest (100), package manifests (`package.json`, `pyproject.toml`) score 90, entry points (`main.py`, `app.py`) score 85, and so on
- **Directory depth** — deeper files get a small penalty (less likely to be central)
- **File size** — very large files get a small penalty (less readable, lower density of insight)

The goal is to answer three questions efficiently: *what does it do*, *what tech does it use*, and *how is it structured* — and the scoring reflects which files best answer each question.

**4. Greedy packing into a token budget**

Files are sorted by score descending and packed into an 80k token budget (≈320k characters). The last file is truncated if it would exceed the budget. The directory tree is always included first — it costs ~500 tokens and gives the LLM strong structural context at very low cost.

**5. One focused prompt**

A single prompt contains the directory tree and selected file contents. The system prompt instructs the model to return only JSON with the three required fields, and `response_format: json_object` is used to enforce structured output.

---

## Project Structure

```
repo-summarizer/
├── app/
│   ├── main.py           # FastAPI app and route definition
│   ├── models.py         # Request/response Pydantic models
│   ├── github_client.py  # GitHub REST API fetching
│   ├── file_selector.py  # File scoring and selection logic
│   ├── llm_client.py     # Nebius LLM API call and response parsing
│   └── summarizer.py     # Orchestration pipeline
├── requirements.txt
└── README.md
```
