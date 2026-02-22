"""
GitHub Repository Summarizer API
Entry point for the FastAPI application.
"""

from dotenv import load_dotenv
load_dotenv()  # loads .env file automatically if present

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from app.models import SummarizeRequest, SummarizeResponse, ErrorResponse
from app.summarizer import summarize_repository
from pathlib import Path
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="GitHub Repository Summarizer",
    description="Summarizes GitHub repositories using LLMs",
    version="1.0.0",
)

# Serve static files (the UI)
static_dir = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.get("/", include_in_schema=False)
async def root():
    return FileResponse(static_dir / "index.html")


@app.post(
    "/summarize",
    response_model=SummarizeResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
async def summarize(request: SummarizeRequest):
    """
    Accept a GitHub repository URL and return a human-readable summary
    of what the project does, its technologies, and its structure.
    """
    logger.info(f"Summarizing repository: {request.github_url}")
    result = await summarize_repository(str(request.github_url))
    return result
