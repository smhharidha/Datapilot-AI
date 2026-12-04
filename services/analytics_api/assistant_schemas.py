from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AssistantHistoryMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Conversation messages cannot be blank.")
        return value


class AssistantChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=4000)
    history: list[AssistantHistoryMessage] = Field(
        default_factory=list,
        max_length=12,
    )
    dataset_version: str = Field(default="original", max_length=80)

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Enter a question for the data assistant.")
        return value


class AssistantChatResponse(BaseModel):
    status: Literal["ok", "unavailable", "error"]
    answer: str = ""
    answer_type: Literal["dataset_grounded", "general"] = "general"
    observations: list[dict[str, Any]] = Field(default_factory=list)
    error_message: str | None = None
    model: str | None = None


class AssistantStatusResponse(BaseModel):
    configured: bool
    model: str


class AssistantConnectionTestResponse(BaseModel):
    status: Literal["connected", "unconfigured", "unavailable"]
    model: str
    message: str
