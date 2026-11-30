"""C1: the OpenAI-compatible chat completions contract (decision 0003).

Request models validate what a client sends; reply models define exactly what
uLLM sends back. A validation failure maps to an OpenAI-format error through
``ApiError.from_validation``. Validators raise ``PydanticCustomError`` whose
type is the OpenAI error code, so the code survives pydantic's error wrapping.
"""

import json
import re
from typing import Annotated, Any, Final, Literal, Self, cast, get_args

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from ullm.core.engine import MAX_CACHE_SALT
from ullm.runner.base import TemplateMessage, TemplateToolCall
from ullm.server.grammar import GrammarSpec, JsonSchema, StructuredKind, ToolCalls
from ullm.server.tools import ToolSpecs, json_object

# --- errors --------------------------------------------------------------------

ErrorType = Literal[
    "invalid_request_error", "authentication_error", "rate_limit_error", "server_error"
]
ErrorCode = Literal[
    "invalid_value",
    "unsupported_parameter",
    "unsupported_value",
    "context_length_exceeded",
    "model_not_found",
    "invalid_api_key",
    "rate_limit_exceeded",
    "queue_full",
    "engine_unavailable",
]
_ERROR_CODES: Final = frozenset(get_args(ErrorCode))
_ERROR_TYPE_BY_STATUS: Final[dict[int, ErrorType]] = {
    400: "invalid_request_error",
    401: "authentication_error",
    404: "invalid_request_error",
    429: "rate_limit_error",
    503: "server_error",
}


class ErrorBody(BaseModel):
    message: str
    type: ErrorType
    param: str | None
    code: ErrorCode


class ErrorResponse(BaseModel):
    """The body of every error reply, and of a mid-stream error event."""

    error: ErrorBody


class ApiError(Exception):
    """An error the API returns to the client in OpenAI's format."""

    def __init__(
        self,
        status: int,
        code: ErrorCode,
        message: str,
        *,
        param: str | None = None,
        retry_after_s: int | None = None,
    ) -> None:
        if status not in _ERROR_TYPE_BY_STATUS:
            raise ValueError(f"no OpenAI error type for HTTP status {status}")
        super().__init__(message)
        self.status = status
        self.code: ErrorCode = code
        self.message = message
        self.param = param
        self.retry_after_s = retry_after_s

    def body(self) -> ErrorResponse:
        return ErrorResponse(
            error=ErrorBody(
                message=self.message,
                type=_ERROR_TYPE_BY_STATUS[self.status],
                param=self.param,
                code=self.code,
            )
        )

    @classmethod
    def from_validation(cls, exc: ValidationError) -> "ApiError":
        """Report one validation problem, as OpenAI does.

        Errors raised by our own validators carry an OpenAI code and win over
        pydantic's generic ones, which can come first when a union fails.
        """
        errors = exc.errors()
        err = next((e for e in errors if e["type"] in _ERROR_CODES), errors[0])
        ctx = err.get("ctx") or {}
        param = ctx.get("param") or ".".join(map(str, _untagged(err["loc"]))) or None
        code = cast(ErrorCode, err["type"]) if err["type"] in _ERROR_CODES else "invalid_value"
        message = err["msg"] if param is None else f"{param}: {err['msg']}"
        return cls(400, code, message, param=param)


def _untagged(loc: tuple[int | str, ...]) -> tuple[int | str, ...]:
    """The location without the role pydantic adds for the message union, so a param reads
    ``messages.0.content`` as it did before the union."""
    if len(loc) > 2 and loc[0] == "messages" and loc[2] in _ROLES:
        return (*loc[:2], *loc[3:])
    return loc


def _reject(
    code: ErrorCode, template: str, param: str | None = None, **values: object
) -> PydanticCustomError:
    """A validation error carrying an OpenAI error code as its type.

    Client-supplied text goes in ``values`` and is referenced as ``{name}`` in
    the template, never formatted into the template itself.
    """
    context: dict[str, object] = dict(values)
    if param is not None:
        context["param"] = param
    return PydanticCustomError(code, template, context or None)


# --- request -------------------------------------------------------------------

MAX_STOP_STRINGS: Final = 4
# StopCheck holds back up to the longest stop string's length minus one, so this bounds it.
MAX_STOP_CHARS: Final = 256
# Other template variables, such as tools or documents, would bypass the field checks below.
TEMPLATE_KWARGS: Final = frozenset({"enable_thinking"})

# OpenAI fields that change the output. uLLM does not implement them yet, so a
# value other than the listed no-op values is rejected rather than ignored.
_UNSUPPORTED_UNLESS: Final[dict[str, tuple[Any, ...]]] = {
    "n": (1,),
    "logprobs": (False,),
    "top_logprobs": (0,),
    "presence_penalty": (0,),
    "frequency_penalty": (0,),
    "logit_bias": ({},),
    "parallel_tool_calls": (True,),
}

# Fields where an explicit null means "use the default", as in OpenAI's API.
_NULL_MEANS_DEFAULT: Final = ("stream", "temperature", "top_p", "top_k")


class ContentPart(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["text"]
    text: str


def _text_parts_only(content: object) -> object:
    # Checked before the str-or-list union, so the error names the real problem
    # instead of "input should be a valid string".
    if isinstance(content, list):
        for part in content:
            kind = part.get("type") if isinstance(part, dict) else None
            if kind != "text":
                raise _reject(
                    "unsupported_value",
                    "content parts of type {kind} are not supported",
                    kind=repr(kind),
                )
    return content


Content = Annotated[str | list[ContentPart], BeforeValidator(_text_parts_only)]


def _text(content: Content | None) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return "\n".join(part.text for part in content)


class TextMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: Literal["system", "developer", "user"]
    content: Content
    name: str | None = None

    def template(self) -> TemplateMessage:
        # developer is OpenAI's newer name for system.
        role: Literal["system", "user"] = "user" if self.role == "user" else "system"
        return TemplateMessage(role=role, content=_text(self.content))


class FunctionCall(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    arguments: str  # JSON text, as OpenAI sends it

    @field_validator("arguments")
    @classmethod
    def _json_object(cls, arguments: str) -> str:
        if json_object(arguments) is None:
            raise _reject("invalid_value", "tool call arguments must be a JSON object", "messages")
        return arguments


class CalledTool(BaseModel):
    """A call from an earlier reply, sent back in the history."""

    model_config = ConfigDict(extra="ignore")

    id: str
    type: Literal["function"]
    function: FunctionCall

    def template(self) -> TemplateToolCall:
        arguments: dict[str, object] = json.loads(self.function.arguments)
        return {
            "type": "function",
            "function": {"name": self.function.name, "arguments": arguments},
        }


class AssistantTurn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: Literal["assistant"]
    content: Content | None = None
    name: str | None = None
    tool_calls: tuple[CalledTool, ...] = ()

    @model_validator(mode="after")
    def _says_something(self) -> Self:
        if self.content is None and not self.tool_calls:
            raise _reject(
                "invalid_value", "an assistant message needs content or tool_calls", "messages"
            )
        return self

    def template(self) -> TemplateMessage:
        # The Qwen3 template fails on a message with calls and no content key (0044).
        message = TemplateMessage(role="assistant", content=_text(self.content))
        if self.tool_calls:
            message["tool_calls"] = [call.template() for call in self.tool_calls]
        return message


class ToolResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: Literal["tool"]
    content: Content
    tool_call_id: str  # the Qwen3 template does not read it, so it is not checked (0044)

    def template(self) -> TemplateMessage:
        return TemplateMessage(role="tool", content=_text(self.content))


Message = Annotated[TextMessage | AssistantTurn | ToolResult, Field(discriminator="role")]
_ROLES: Final = frozenset(
    role
    for m in (TextMessage, AssistantTurn, ToolResult)
    for role in get_args(m.model_fields["role"].annotation)
)

MAX_TOOLS: Final = 128
_TOOL_NAME: Final = re.compile(r"[A-Za-z0-9_-]{1,64}")


class FunctionDef(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    description: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    strict: bool | None = None

    @field_validator("name")
    @classmethod
    def _plain_name(cls, name: str) -> str:
        if not _TOOL_NAME.fullmatch(name):
            raise _reject(
                "invalid_value", "a tool name is 1 to 64 of A-Z, a-z, 0-9, _ and -", "tools"
            )
        return name

    @field_validator("parameters")
    @classmethod
    def _required_names(cls, parameters: dict[str, Any]) -> dict[str, Any]:
        required = parameters.get("required", [])
        if not (isinstance(required, list) and all(isinstance(r, str) for r in required)):
            raise _reject("invalid_value", "parameters.required must list names", "tools")
        return parameters


class ToolDef(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["function"]
    function: FunctionDef


class ChosenFunction(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str


class NamedToolChoice(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["function"]
    function: ChosenFunction


class TextFormat(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["text"]


class JsonObjectFormat(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["json_object"]


class JsonSchemaSpec(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    name: str
    description: str | None = None
    # `schema` shadows a BaseModel attribute, hence the alias.
    json_schema: dict[str, Any] = Field(default_factory=dict, alias="schema")
    strict: bool | None = None  # the schema is always enforced (0048)

    @field_validator("name")
    @classmethod
    def _plain_name(cls, name: str) -> str:
        if not _TOOL_NAME.fullmatch(name):
            raise _reject(
                "invalid_value",
                "a schema name is 1 to 64 of A-Z, a-z, 0-9, _ and -",
                "response_format",
            )
        return name


class JsonSchemaFormat(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["json_schema"]
    json_schema: JsonSchemaSpec


ResponseFormat = Annotated[
    TextFormat | JsonObjectFormat | JsonSchemaFormat, Field(discriminator="type")
]


class StreamOptions(BaseModel):
    model_config = ConfigDict(extra="ignore")

    include_usage: bool = False


class ChatCompletionRequest(BaseModel):
    """``POST /v1/chat/completions``. Unknown fields are kept in ``ignored_fields``."""

    model_config = ConfigDict(extra="allow")

    model: str = Field(min_length=1)
    messages: list[Message] = Field(min_length=1)
    stream: bool = False
    stream_options: StreamOptions | None = None
    max_tokens: int | None = Field(default=None, ge=1)
    max_completion_tokens: int | None = Field(default=None, ge=1)
    temperature: float = Field(default=1.0, ge=0.0, le=2.0)
    top_p: float = Field(default=1.0, gt=0.0, le=1.0)
    stop: tuple[str, ...] = ()
    seed: int | None = None
    tools: tuple[ToolDef, ...] = ()
    tool_choice: Literal["none", "auto", "required"] | NamedToolChoice | None = None
    response_format: ResponseFormat | None = None
    # Extensions beyond OpenAI's API.
    top_k: int = Field(default=0, ge=0)  # 0 means off
    chat_template_kwargs: dict[str, StrictBool] | None = None
    # vLLM's field: requests with different salts never share prefix-cache blocks (0039).
    cache_salt: str | None = Field(default=None, min_length=1, max_length=MAX_CACHE_SALT)

    @model_validator(mode="before")
    @classmethod
    def _screen_fields(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        for field, allowed in _UNSUPPORTED_UNLESS.items():
            value = data.get(field)
            if value is not None and value not in allowed:
                raise _reject(
                    "unsupported_parameter", "{field} is not supported", field, field=field
                )
        return {k: v for k, v in data.items() if not (k in _NULL_MEANS_DEFAULT and v is None)}

    @field_validator("stop", mode="before")
    @classmethod
    def _normalise_stop(cls, stop: object) -> object:
        if stop is None:
            return ()
        stops = [stop] if isinstance(stop, str) else stop
        if not isinstance(stops, list):
            return stops  # let pydantic report the type error
        if len(stops) > MAX_STOP_STRINGS:
            raise _reject("invalid_value", "at most {n} stop strings", "stop", n=MAX_STOP_STRINGS)
        if any(s == "" for s in stops):
            raise _reject("invalid_value", "stop strings must not be empty", "stop")
        if any(isinstance(s, str) and len(s) > MAX_STOP_CHARS for s in stops):
            raise _reject(
                "invalid_value",
                "stop strings have at most {n} characters",
                "stop",
                n=MAX_STOP_CHARS,
            )
        return tuple(stops)

    @field_validator("tools", mode="before")
    @classmethod
    def _bounded_tools(cls, tools: object) -> object:
        if tools is None:
            return ()
        if isinstance(tools, list) and len(tools) > MAX_TOOLS:
            raise _reject("invalid_value", "at most {n} tools", "tools", n=MAX_TOOLS)
        return tools

    @field_validator("chat_template_kwargs", mode="before")
    @classmethod
    def _known_template_kwargs(cls, kwargs: object) -> object:
        if isinstance(kwargs, dict):
            for key in kwargs.keys() - TEMPLATE_KWARGS:
                raise _reject(
                    "unsupported_parameter",
                    "chat template option {key} is not supported",
                    "chat_template_kwargs",
                    key=repr(key),
                )
        return kwargs

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.stream_options is not None and not self.stream:
            raise _reject(
                "invalid_value",
                "stream_options is only allowed when stream is true",
                "stream_options",
            )
        names = [tool.function.name for tool in self.tools]
        if len(set(names)) != len(names):
            raise _reject("invalid_value", "two tools have the same name", "tools")
        if self.tool_choice is not None and not self.tools:
            raise _reject("invalid_value", "tool_choice is only allowed with tools", "tool_choice")
        if (
            isinstance(self.tool_choice, NamedToolChoice)
            and self.tool_choice.function.name not in names
        ):
            raise _reject(
                "invalid_value",
                "tool_choice names {name}, which is not among the tools",
                "tool_choice",
                name=repr(self.tool_choice.function.name),
            )
        enforced = self.tool_choice == "required" or isinstance(self.tool_choice, NamedToolChoice)
        if not enforced and any(t.function.strict for t in self.tools):
            raise _reject(
                "unsupported_value",
                "strict tools need tool_choice required or a named tool",
                "tools",
            )
        json_out = isinstance(self.response_format, JsonObjectFormat | JsonSchemaFormat)
        if json_out and self.tools and self.tool_choice != "none":
            raise _reject(
                "unsupported_value",
                "a JSON response_format cannot be combined with tools the model may call",
                "response_format",
            )
        both = self.max_tokens is not None and self.max_completion_tokens is not None
        if both and self.max_tokens != self.max_completion_tokens:
            raise _reject(
                "invalid_value", "max_tokens and max_completion_tokens disagree", "max_tokens"
            )
        return self

    @property
    def output_limit(self) -> int | None:
        """The requested output limit; ``None`` means the server default applies."""
        return self.max_completion_tokens or self.max_tokens

    @property
    def include_usage(self) -> bool:
        return self.stream_options is not None and self.stream_options.include_usage

    @property
    def tool_specs(self) -> ToolSpecs | None:
        """Each offered tool's required arguments; None when the model is offered none."""
        if not self.tools or self.tool_choice == "none":
            return None
        return {
            t.function.name: frozenset(t.function.parameters.get("required", ()))
            for t in self.tools
        }

    @property
    def grammar(self) -> GrammarSpec | None:
        """What structured output enforces; None when nothing is (0048)."""
        match self.response_format:
            case JsonObjectFormat():
                return JsonSchema({"type": "object"})
            case JsonSchemaFormat(json_schema=spec):
                return JsonSchema(spec.json_schema)
        if self.tool_choice == "required" or isinstance(self.tool_choice, NamedToolChoice):
            tools = {t.function.name: t.function.parameters for t in self.tools}
            only = self.tool_choice.function.name if self.tool_choice != "required" else None
            return ToolCalls(tools, only)
        return None

    @property
    def structured_kind(self) -> StructuredKind | None:
        match self.response_format:
            case JsonObjectFormat():
                return "json_object"
            case JsonSchemaFormat():
                return "json_schema"
        if self.tool_choice == "required":
            return "tool_required"
        if isinstance(self.tool_choice, NamedToolChoice):
            return "tool_named"
        return None

    @property
    def template_tools(self) -> list[dict[str, Any]]:
        """The tools as the chat template reads them; none for ``tool_choice: "none"`` (0044)."""
        if self.tool_choice == "none":
            return []
        return [
            t.model_dump(exclude_none=True, exclude={"function": {"strict"}}) for t in self.tools
        ]

    @property
    def ignored_fields(self) -> list[str]:
        return sorted(self.model_extra or {})


# --- replies -------------------------------------------------------------------

FinishReason = Literal["stop", "length", "tool_calls"]  # the server decides tool_calls (0009)


class PromptTokensDetails(BaseModel):
    cached_tokens: int = Field(default=0, ge=0)


class Usage(BaseModel):
    """Exact token counts, taken from the engine, never estimated."""

    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    prompt_tokens_details: PromptTokensDetails

    @classmethod
    def of(cls, prompt_tokens: int, completion_tokens: int, cached_tokens: int = 0) -> "Usage":
        return cls(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            prompt_tokens_details=PromptTokensDetails(cached_tokens=cached_tokens),
        )


class FunctionCalled(BaseModel):
    name: str
    arguments: str  # JSON text, as OpenAI sends it


class ToolCallOut(BaseModel):
    id: str
    type: Literal["function"] = "function"
    function: FunctionCalled


class ToolCallDelta(ToolCallOut):
    index: int


class AssistantMessage(BaseModel):
    role: Literal["assistant"] = "assistant"
    content: str | None
    # Left out when empty, so a reply with no calls is byte for byte the one before A2.
    tool_calls: list[ToolCallOut] = Field(default_factory=list, exclude_if=lambda calls: not calls)


class Choice(BaseModel):
    index: int = 0
    message: AssistantMessage
    finish_reason: FinishReason
    logprobs: None = None


class ChatCompletion(BaseModel):
    """The non-streaming reply."""

    id: str
    object: Literal["chat.completion"] = "chat.completion"
    created: int
    model: str
    choices: list[Choice]
    usage: Usage
    system_fingerprint: str | None = None


class Delta(BaseModel):
    role: Literal["assistant"] | None = None
    content: str | None = None
    tool_calls: list[ToolCallDelta] | None = None


class ChunkChoice(BaseModel):
    index: int = 0
    delta: Delta
    finish_reason: FinishReason | None = None
    logprobs: None = None


class ChatCompletionChunk(BaseModel):
    """One streaming event. The usage chunk has ``choices == []``."""

    id: str
    object: Literal["chat.completion.chunk"] = "chat.completion.chunk"
    created: int
    model: str
    choices: list[ChunkChoice]
    usage: Usage | None = None
    system_fingerprint: str | None = None


class ModelCard(BaseModel):
    id: str
    object: Literal["model"] = "model"
    created: int
    owned_by: str = "ullm"


class ModelList(BaseModel):
    """``GET /v1/models``."""

    object: Literal["list"] = "list"
    data: list[ModelCard]
