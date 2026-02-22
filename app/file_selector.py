"""
File scoring and selection module.

This is the core of our context management strategy.
We score every file in the repository by how useful it is
for understanding the project, then greedily pack the highest-scored
files into our token budget.

Design philosophy:
- The goal is to answer three questions: what does it do, what tech does it use, how is it structured?
- README answers "what does it do"
- Config/manifest files answer "what tech does it use"
- Entry points and key source files answer "how is it structured"
- We never need lock files, binaries, generated code, or vendor files
"""

import re
import logging
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Token budget
# We assume ~4 chars per token. With a 128k context model we have plenty of
# room, but we keep a conservative budget to leave space for the prompt and
# response. Adjust this if using a smaller model.
# ---------------------------------------------------------------------------
TOKEN_BUDGET = 80_000
CHARS_PER_TOKEN = 4
CHAR_BUDGET = TOKEN_BUDGET * CHARS_PER_TOKEN


# ---------------------------------------------------------------------------
# Blocklist: paths/patterns we never want to include
# ---------------------------------------------------------------------------
BLOCKED_PATH_PATTERNS = [
    # Dependency directories
    r"node_modules/",
    r"vendor/",
    r"\.venv/",
    r"venv/",
    r"env/",
    r"__pycache__/",
    r"\.git/",
    # Build output
    r"dist/",
    r"build/",
    r"out/",
    r"\.next/",
    r"target/",        # Rust/Java
    r"\.gradle/",
    # Lock files (pure noise)
    r"package-lock\.json$",
    r"yarn\.lock$",
    r"poetry\.lock$",
    r"Pipfile\.lock$",
    r"Cargo\.lock$",
    r"composer\.lock$",
    r"Gemfile\.lock$",
    r"uv\.lock$",
    # Generated / minified
    r"\.min\.js$",
    r"\.min\.css$",
    r"\.map$",
    # Binary / media
    r"\.(png|jpg|jpeg|gif|svg|ico|webp|pdf|zip|tar|gz|exe|bin|woff|woff2|ttf|eot)$",
    # IDE / OS noise
    r"\.DS_Store$",
    r"\.idea/",
    r"\.vscode/",
    # Test snapshots and fixtures (usually large and low signal)
    r"__snapshots__/",
    r"fixtures/.*\.(json|xml)$",
    # Changelogs / licenses (informative but low priority, handled separately)
]

BLOCKED_PATTERN_RE = re.compile("|".join(BLOCKED_PATH_PATTERNS), re.IGNORECASE)


# ---------------------------------------------------------------------------
# Priority scores by filename / path pattern
# Higher = more important, included first
# ---------------------------------------------------------------------------
PRIORITY_RULES: list[tuple[re.Pattern, int]] = [
    # README is the single most valuable file
    (re.compile(r"^README(\..+)?$", re.IGNORECASE), 100),

    # Package manifests — reveal tech stack and dependencies
    (re.compile(r"^(pyproject\.toml|setup\.py|setup\.cfg|Pipfile)$"), 90),
    (re.compile(r"^package\.json$"), 90),
    (re.compile(r"^Cargo\.toml$"), 90),
    (re.compile(r"^go\.mod$"), 90),
    (re.compile(r"^(pom\.xml|build\.gradle(\.kts)?)$"), 90),
    (re.compile(r"^Gemfile$"), 90),
    (re.compile(r"^composer\.json$"), 90),
    (re.compile(r"^mix\.exs$"), 90),

    # Docker / CI — reveals deployment context
    (re.compile(r"^Dockerfile(\..*)?$"), 80),
    (re.compile(r"^docker-compose(\..*)?\.ya?ml$"), 80),
    (re.compile(r"^\.github/workflows/.+\.ya?ml$"), 70),

    # Common entry points
    (re.compile(r"^(main|app|index|server|cli|manage)\.(py|ts|js|go|rs|rb|java|kt)$"), 85),
    (re.compile(r"^src/(main|app|index|server|cli)\.(py|ts|js|go|rs|rb|java|kt)$"), 85),

    # Root-level __init__.py (package entry)
    (re.compile(r"^[^/]+/__init__\.py$"), 75),
    (re.compile(r"^src/[^/]+/__init__\.py$"), 75),

    # Config files at root
    (re.compile(r"^\.(eslintrc|prettierrc|babelrc|flake8|mypy\.ini)(\..*)?$"), 60),
    (re.compile(r"^(tsconfig|jest\.config|webpack\.config|vite\.config)\.(json|js|ts)$"), 60),

    # Source files in typical source dirs
    (re.compile(r"^src/"), 55),
    (re.compile(r"^lib/"), 55),
    (re.compile(r"^pkg/"), 55),

    # Test files — useful for understanding intended behavior
    (re.compile(r"^(tests?|spec|__tests__)/.+\.(py|ts|js|go|rs|rb)$"), 40),
]


@dataclass
class ScoredFile:
    path: str
    score: int
    size: int  # in bytes


def _filename(path: str) -> str:
    """Return just the filename from a path."""
    return path.split("/")[-1]


def _depth(path: str) -> int:
    """Return directory depth (0 = root level file)."""
    return path.count("/")


def score_file(path: str, size: int) -> Optional[int]:
    """
    Score a file for inclusion. Returns None if the file should be blocked.
    Higher scores = higher priority.
    """
    # Block check first
    if BLOCKED_PATTERN_RE.search(path):
        return None

    # Skip very large files — they're rarely the most readable/useful
    # 100kb limit per file
    if size > 100_000:
        logger.debug(f"Skipping large file ({size} bytes): {path}")
        return None

    fname = _filename(path)
    base_score = 30  # default score for any non-blocked source file

    # Apply priority rules (take the highest matching score)
    for pattern, rule_score in PRIORITY_RULES:
        if pattern.search(path) or pattern.search(fname):
            base_score = max(base_score, rule_score)

    # Penalty for depth — deeply nested files are usually less central
    depth_penalty = _depth(path) * 3
    base_score -= depth_penalty

    # Penalty for size — prefer concise, readable files
    # Files over 20kb get a small penalty
    if size > 20_000:
        base_score -= 10

    return max(base_score, 1)  # never go below 1


def select_files(files: list[dict]) -> list[str]:
    """
    Given a list of file entries from the GitHub tree API,
    return an ordered list of file paths to fetch, from most to least important.

    The caller should respect this order and stop fetching once the
    char budget is reached.
    """
    scored = []
    for f in files:
        path = f["path"]
        size = f.get("size", 0)
        score = score_file(path, size)
        if score is not None:
            scored.append(ScoredFile(path=path, score=score, size=size))

    # Sort by score descending, then by size ascending (prefer smaller files of equal score)
    scored.sort(key=lambda f: (-f.score, f.size))

    logger.info(f"Scored {len(scored)} files out of {len(files)} total")

    return [f.path for f in scored]


def build_directory_tree(files: list[dict]) -> str:
    """
    Build a compact directory tree string from the file list.
    This is included in every prompt — it's cheap in tokens but gives
    the LLM strong structural context.
    """
    paths = sorted(f["path"] for f in files if f["type"] == "blob")

    lines = []
    seen_dirs = set()

    for path in paths:
        parts = path.split("/")
        # Show directory structure
        for i in range(1, len(parts)):
            dir_path = "/".join(parts[:i])
            if dir_path not in seen_dirs:
                indent = "  " * (i - 1)
                lines.append(f"{indent}{parts[i-1]}/")
                seen_dirs.add(dir_path)
        # Show file
        indent = "  " * (len(parts) - 1)
        lines.append(f"{indent}{parts[-1]}")

    return "\n".join(lines)
