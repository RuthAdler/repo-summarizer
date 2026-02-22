"""
Request and response models for the API.
"""

from pydantic import BaseModel, HttpUrl, field_validator
from typing import List


class SummarizeRequest(BaseModel):
    github_url: HttpUrl

    @field_validator("github_url")
    @classmethod
    def must_be_github(cls, v):
        if "github.com" not in str(v):
            raise ValueError("URL must be a GitHub repository URL")
        return v


class SummarizeResponse(BaseModel):
    summary: str
    technologies: List[str]
    structure: str


class ErrorResponse(BaseModel):
    status: str = "error"
    message: str
