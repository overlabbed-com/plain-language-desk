"""Strict request models shared by HTTP and MCP surfaces."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_TEXT_CHARS = 200_000
MAX_AUDIENCE_CHARS = 500
DOCUMENT_TYPES = ("general", "procedure", "policy", "ui_copy", "email")


class ScoreInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    document_id: str | None = Field(default=None, max_length=200)
    ruleset: str | None = Field(default=None, max_length=100)
    bar: int | None = Field(default=None, ge=1, le=100)
    language: str | None = Field(default=None, max_length=16)
    language_override: bool = False
    profile: str | None = Field(default=None, max_length=100)
    audience_preset: str | None = Field(default=None, max_length=100)
    editorial_advisory: bool = False
    protected_terms: list[str] = Field(default_factory=list, max_length=200)
    glossary: dict[str, str] = Field(default_factory=dict)

    @field_validator("text")
    @classmethod
    def text_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must not be blank")
        return value

    @field_validator("protected_terms")
    @classmethod
    def terms_valid(cls, values: list[str]) -> list[str]:
        cleaned = []
        total = 0
        for item in values:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("protected_terms must contain non-empty strings")
            if len(item) > 200:
                raise ValueError("each protected term must be at most 200 characters")
            total += len(item)
            cleaned.append(item)
        if total > 20_000:
            raise ValueError("protected_terms total length must be at most 20000 characters")
        return cleaned

    @model_validator(mode="after")
    def glossary_valid(self) -> "ScoreInput":
        if len(self.glossary) > 100:
            raise ValueError("glossary must contain at most 100 entries")
        for term, definition in self.glossary.items():
            if not term.strip() or not isinstance(definition, str) or not definition.strip():
                raise ValueError("glossary entries need a non-empty term and definition")
            if len(term) > 200 or len(definition) > 200:
                raise ValueError("glossary term and definition must be at most 200 characters")
        return self


class ImproveInput(ScoreInput):
    mode: Literal["minimal", "full"] = "full"
    audience: str = Field(default="", max_length=MAX_AUDIENCE_CHARS)
    max_rounds: int | None = Field(default=None, ge=1, le=5)
    force: bool = False
    candidates: int = Field(default=1, ge=1, le=4)
    ranking: bool = False
    mechanics_policy: Literal["advisory", "mechanics_passed"] = "advisory"
    document_type: Literal["general", "procedure", "policy", "ui_copy", "email"] = "general"
    idempotency_key: str | None = Field(default=None, max_length=128)


class BatchDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    document_id: str | None = Field(default=None, max_length=200)
    language_override: bool = False

    @field_validator("text")
    @classmethod
    def text_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must not be blank")
        return value


class BatchScoreInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    documents: list[BatchDocument] = Field(min_length=1, max_length=50)
    ruleset: str | None = Field(default=None, max_length=100)
    bar: int | None = Field(default=None, ge=1, le=100)
    language: str | None = Field(default=None, max_length=16)
