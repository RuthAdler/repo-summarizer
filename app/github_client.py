"""
GitHub REST API client.

Fetches repository file trees and individual file contents
without cloning — only downloads what we actually need.
"""

import os
import base64
import logging
import httpx
from typing import Optional

logger = logging.getLogger(__name__)

GITHUB_API_BASE = "https://api.github.com"
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")  # Optional: increases rate limits


def _get_headers() -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    return headers


def parse_github_url(url: str) -> tuple[str, str]:
    """
    Extract owner and repo name from a GitHub URL.
    Handles formats like:
      - https://github.com/owner/repo
      - https://github.com/owner/repo.git
      - https://github.com/owner/repo/tree/main
    """
    parts = url.rstrip("/").replace(".git", "").split("github.com/")
    if len(parts) < 2:
        raise ValueError(f"Cannot parse GitHub URL: {url}")
    path_parts = parts[1].split("/")
    if len(path_parts) < 2:
        raise ValueError(f"URL does not point to a repository: {url}")
    return path_parts[0], path_parts[1]


async def fetch_repo_tree(owner: str, repo: str, client: httpx.AsyncClient) -> list[dict]:
    """
    Fetch the full recursive file tree of the repository in a single API call.
    Returns a flat list of file entries with path and type.
    """
    # First get the default branch
    repo_resp = await client.get(
        f"{GITHUB_API_BASE}/repos/{owner}/{repo}",
        headers=_get_headers(),
    )

    if repo_resp.status_code == 404:
        raise ValueError(f"Repository not found or is private: {owner}/{repo}")
    if repo_resp.status_code == 403:
        raise ValueError("GitHub API rate limit exceeded. Set GITHUB_TOKEN env var to increase limits.")
    repo_resp.raise_for_status()

    default_branch = repo_resp.json().get("default_branch", "main")
    logger.info(f"Default branch: {default_branch}")

    # Fetch full recursive tree
    tree_resp = await client.get(
        f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/trees/{default_branch}?recursive=1",
        headers=_get_headers(),
    )
    tree_resp.raise_for_status()

    tree_data = tree_resp.json()

    if tree_data.get("truncated"):
        logger.warning("Repository tree was truncated by GitHub API (very large repo)")

    return [item for item in tree_data.get("tree", []) if item["type"] == "blob"]


async def fetch_file_content(
    owner: str, repo: str, path: str, client: httpx.AsyncClient
) -> Optional[str]:
    """
    Fetch the decoded text content of a single file.
    Returns None if the file is binary or cannot be decoded.
    """
    resp = await client.get(
        f"{GITHUB_API_BASE}/repos/{owner}/{repo}/contents/{path}",
        headers=_get_headers(),
    )

    if resp.status_code == 404:
        return None
    resp.raise_for_status()

    data = resp.json()
    if data.get("encoding") != "base64":
        return None

    try:
        content = base64.b64decode(data["content"]).decode("utf-8")
        return content
    except (UnicodeDecodeError, Exception):
        # Binary file — skip it
        return None
