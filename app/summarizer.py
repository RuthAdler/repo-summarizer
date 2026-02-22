"""
Orchestrator: ties together GitHub fetching, file selection, and LLM summarization.
"""

import logging
import httpx
from fastapi import HTTPException

from app.github_client import parse_github_url, fetch_repo_tree, fetch_file_content
from app.file_selector import select_files, build_directory_tree, CHAR_BUDGET
from app.llm_client import call_llm
from app.models import SummarizeResponse

logger = logging.getLogger(__name__)


async def summarize_repository(github_url: str) -> SummarizeResponse:
    """
    Main pipeline:
    1. Parse the GitHub URL
    2. Fetch the repo file tree (one API call)
    3. Score and select which files to read
    4. Fetch file contents greedily until token budget is used
    5. Call LLM with directory tree + selected file contents
    6. Return structured response
    """
    # Step 1: Parse URL
    try:
        owner, repo = parse_github_url(github_url)
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"status": "error", "message": str(e)})

    repo_name = f"{owner}/{repo}"
    logger.info(f"Processing repository: {repo_name}")

    async with httpx.AsyncClient(timeout=30.0) as client:
        # Step 2: Fetch file tree
        try:
            tree = await fetch_repo_tree(owner, repo, client)
        except ValueError as e:
            raise HTTPException(status_code=404, detail={"status": "error", "message": str(e)})
        except httpx.HTTPStatusError as e:
            raise HTTPException(
                status_code=502,
                detail={"status": "error", "message": f"GitHub API error: {e.response.status_code}"},
            )

        if not tree:
            raise HTTPException(
                status_code=422,
                detail={"status": "error", "message": "Repository appears to be empty"},
            )

        # Step 3: Score and rank files
        ranked_paths = select_files(tree)
        logger.info(f"Selected {len(ranked_paths)} candidate files")

        # Step 4: Fetch contents greedily within budget
        # Always build the directory tree — it's cheap and high signal
        directory_tree = build_directory_tree(tree)
        chars_used = len(directory_tree)

        file_contents: dict[str, str] = {}
        files_fetched = 0

        for path in ranked_paths:
            remaining = CHAR_BUDGET - chars_used
            if remaining <= 0:
                logger.info(f"Budget exhausted after {files_fetched} files")
                break

            content = await fetch_file_content(owner, repo, path, client)
            if content is None:
                continue  # Binary or fetch failed — skip

            # Truncate this file if it would exceed remaining budget
            if len(content) > remaining:
                content = content[:remaining] + f"\n\n... [truncated — file too large]"
                file_contents[path] = content
                chars_used += len(content)
                files_fetched += 1
                logger.info(f"Truncated file: {path}")
                break  # This was the last file

            file_contents[path] = content
            chars_used += len(content)
            files_fetched += 1

        logger.info(
            f"Sending {files_fetched} files to LLM "
            f"(~{chars_used // 4} tokens used out of {CHAR_BUDGET // 4} budget)"
        )

        if not file_contents:
            raise HTTPException(
                status_code=422,
                detail={
                    "status": "error",
                    "message": "No readable files found in the repository",
                },
            )

    # Step 5: Call LLM
    try:
        result = await call_llm(
            repo_name=repo_name,
            directory_tree=directory_tree,
            file_contents=file_contents,
        )
    except EnvironmentError as e:
        raise HTTPException(status_code=500, detail={"status": "error", "message": str(e)})
    except ValueError as e:
        raise HTTPException(status_code=500, detail={"status": "error", "message": str(e)})
    except Exception as e:
        logger.error(f"LLM call failed: {e}")
        raise HTTPException(
            status_code=500,
            detail={"status": "error", "message": "Failed to generate summary. Please try again."},
        )

    return result
