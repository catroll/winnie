"""Tools the assistant may call during a turn.

Every tool returns plain text that is safe to put in the model context: no
exceptions escape and no response is unbounded. Most tools are read-only or
write only the assistant's memory; the local file/command tools are the
exception. Their side effects live in ``local.py``, are confined or audited,
and commands and overwrites require a confirmation in a later turn.
"""

from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import logging
import re
import socket
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx

from winnie_assistant.index_client import IndexClient, IndexUnavailable
from winnie_local import (
    ListFiles,
    LocalExecutor,
    LocalToolError,
    ReadFile,
    RunCommand,
    WriteFile,
)
from winnie_assistant.memory import MemoryStore
from winnie_assistant.news import NewsGateway
from winnie_assistant.notify import Notifier
from winnie_assistant.mail import MailGateway
from winnie_assistant.mail_tools import (
    MAIL_READ_TOOLS,
    MAIL_TOOL_SCHEMAS,
    MailToolError,
    MailToolMixin,
)
from winnie_assistant.phone import PhoneGateway
from winnie_assistant.phone_tools import (
    PHONE_TOOL_SCHEMAS,
    PHONE_TOOLS,
    PhoneToolError,
    PhoneToolMixin,
)
from winnie_assistant.scheduler import AssistantScheduler, TaskDefinitionError
from winnie_assistant.search import SearchProvider
from winnie_assistant.gold import GoldError, GoldWatch
from winnie_assistant.weather import WeatherError, WeatherService

logger = logging.getLogger(__name__)

MAX_FETCH_BYTES = 2_000_000

# Read-only views of the owner's task board. Separate from the scheduled-task
# tools above, which manage the assistant's own jobs.
PROJECT_TOOLS = frozenset(
    {"list_projects", "list_project_tasks", "read_project_task"}
)
MAX_REDIRECTS = 3
FETCH_USER_AGENT = "Mozilla/5.0 (compatible; Winnie/0.1; personal assistant)"

_SCRIPT = re.compile(r"<(script|style|noscript)\b.*?</\1>", re.IGNORECASE | re.DOTALL)
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES = re.compile(r"\n{3,}")

TASK_MANAGEMENT_TOOLS = frozenset({"schedule_task", "list_tasks", "cancel_task"})
LOCAL_FILE_TOOLS = frozenset({"list_files", "read_file", "write_file"})
LOCAL_COMMAND_TOOLS = frozenset({"run_command"})
LOCAL_TOOLS = LOCAL_FILE_TOOLS | LOCAL_COMMAND_TOOLS | {"confirm_action"}
NEWS_TOOLS = frozenset(
    {"news_status", "news_run", "news_run_status", "news_drafts", "news_read_draft"}
)


class ProjectBoard(Protocol):
    """What the assistant needs from the projects capability.

    A Protocol rather than an import: capability packages must not depend on
    each other, so the seam is the three calls the tools make. The host injects
    the real ``ProjectService``.
    """

    async def list_projects(
        self, user_id: str, *, include_archived: bool = ...
    ) -> Any: ...

    async def list_tasks(self, user_id: str, **kwargs: Any) -> Any: ...

    async def resolve_task(self, user_id: str, ref: str) -> Any: ...


class ToolError(RuntimeError):
    """A tool call that cannot be completed for a reportable reason."""


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Search the public web for current information: news, weather, "
                "prices or anything after your training data. Cite the result "
                "URL you used."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query."},
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 10,
                        "description": "Number of results; default 5.",
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_page",
            "description": (
                "Fetch one public http(s) page and return its readable text. Use "
                "it after a web search when the snippet is not enough."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Absolute http(s) URL."}
                },
                "required": ["url"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_documents",
            "description": (
                "Search the owner's local documents: their notes, projects, and "
                "the assistant's own memory and past conversations (paths under "
                "Winnie/). Use it whenever the user refers to something said, "
                "written or decided before. Returns path, heading, line range "
                "and a snippet; cite path:line."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "queries": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 4,
                        "description": (
                            "Two or three paraphrases to try in one call; results "
                            "are merged by path and line."
                        ),
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                },
                "anyOf": [{"required": ["query"]}, {"required": ["queries"]}],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_document",
            "description": (
                "Read a local document returned by search_documents, optionally "
                "a line window. The index revalidates the file before returning "
                "it, so the text is current."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path as returned by search_documents.",
                    },
                    "from_line": {"type": "integer", "minimum": 1},
                    "lines": {"type": "integer", "minimum": 1, "maximum": 200},
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": (
                "Store one durable fact in long-term memory (a Markdown file the "
                "owner can edit). Use it when the user asks you to remember "
                "something, or states a stable preference, identity fact or "
                "relationship. A rule about how to answer belongs in "
                "procedures or constraints: those, plus identity and "
                "preferences, are in the system prompt every turn, while the "
                "other categories are only found by searching."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": [
                            "identity",
                            "preferences",
                            "people",
                            "projects",
                            "domain",
                            "procedures",
                            "constraints",
                            "resources",
                            "episodes",
                            "unsorted",
                        ],
                        "description": (
                            "identity/preferences/procedures/constraints are "
                            "always in the prompt; the rest are search-only."
                        ),
                    },
                    "text": {
                        "type": "string",
                        "description": "One self-contained sentence.",
                    },
                },
                "required": ["category", "text"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "schedule_task",
            "description": (
                "Create a recurring task that runs on its own and writes the "
                "result to a conversation. Only call this after the user has "
                "explicitly agreed to the schedule and to what the task should "
                "do; never create one from a passing remark. Schedule forms: "
                "'every 15m' (minimum 5m), 'daily 07:30', 'weekly mon 09:00'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Short label."},
                    "schedule": {
                        "type": "string",
                        "description": "e.g. 'daily 07:30' or 'every 2h'.",
                    },
                    "prompt": {
                        "type": "string",
                        "description": (
                            "The instruction the task runs at each fire time, "
                            "written as a message to yourself."
                        ),
                    },
                    "webhook": {
                        "type": "string",
                        "description": (
                            "Optional http(s) URL that receives the result, for "
                            "phone delivery."
                        ),
                    },
                },
                "required": ["title", "schedule", "prompt"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_tasks",
            "description": "List scheduled tasks with id, schedule, next run and last status.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_task",
            "description": (
                "Cancel one scheduled task by id. Confirm which task with the "
                "user first; this deletes it and its schedule."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "Task id from list_tasks."}
                },
                "required": ["id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_projects",
            "description": (
                "List the owner's projects with their key prefix, kind, status "
                "and open/done task counts. Start here when the question is "
                "about the owner's own work rather than the assistant's jobs."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_project_tasks",
            "description": (
                "List tasks across every project, or inside one. Filters: "
                "project (key prefix like H, or a name), state, priority, label "
                "and free text. Returns one line per task with its key."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project": {
                        "type": "string",
                        "description": "Key prefix (H) or project name. Omit for all projects.",
                    },
                    "state": {
                        "type": "string",
                        "enum": ["open", "done", "all"],
                        "description": "Default open: unfinished work.",
                    },
                    "priority": {
                        "type": "string",
                        "enum": ["P0", "P1", "P2", "P3", "none"],
                    },
                    "label": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Every listed label must be present.",
                    },
                    "search": {
                        "type": "string",
                        "description": "Substring of the title or description.",
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_project_task",
            "description": (
                "Read one task by key (H-27), older id (H-038) or id, including "
                "its Markdown description and its comment trail."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ref": {
                        "type": "string",
                        "description": "Task key, older id, or id.",
                    }
                },
                "required": ["ref"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "news_status",
            "description": (
                "Report the news pipeline's state: whether a model is bound, how "
                "many events are stored, whether a run is active and the latest "
                "run's status."
            ),
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "news_run",
            "description": (
                "Start a news run now: collect the configured sources, group reports "
                "into events, write one draft per event and review it. Returns a run "
                "id immediately; the run continues in the background and may take "
                "minutes. Ask the user before starting a run that spends model calls."
            ),
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "news_run_status",
            "description": (
                "Show one news run's stage progress and counts. Omit run_id for the "
                "most recent run."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "run_id": {
                        "type": "string",
                        "description": "Run id; omit for the latest run.",
                    }
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "news_drafts",
            "description": (
                "List the drafts a run produced with event id, title, revision and "
                "review status. Omit run_id for the most recent run."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "run_id": {
                        "type": "string",
                        "description": "Run id; omit for the latest run.",
                    }
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "news_read_draft",
            "description": (
                "Read one news draft as Markdown. Cite the run id and event id you "
                "used. A draft is not published; a needs_human review needs a person."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "event_id": {
                        "type": "string",
                        "description": "Event id from news_drafts.",
                    },
                    "run_id": {
                        "type": "string",
                        "description": "Run id; omit for the latest run.",
                    },
                },
                "required": ["event_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": (
                "List a directory in the configured local workspace. Entries "
                "marked [protected], [credential] or [outside] cannot be read. "
                "Paths are absolute or relative to the workspace root."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Directory; default the workspace root.",
                    }
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": (
                "Read a UTF-8 text file from the workspace. Returns the path, "
                "line range, sha256 and text. Read before overwriting and pass "
                "the sha256 as expected_sha256. Use run_command for files over "
                "the size limit."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start_line": {"type": "integer", "minimum": 1},
                    "max_lines": {"type": "integer", "minimum": 1, "maximum": 2000},
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": (
                "Create or change a UTF-8 text file in the workspace. mode=create "
                "fails if the file exists; overwrite requires expected_sha256 "
                "from read_file; append adds to an existing file. Overwrite and "
                "append return a PENDING id and write nothing until the user "
                "confirms and you call confirm_action on the next turn."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "mode": {
                        "type": "string",
                        "enum": ["create", "overwrite", "append"],
                    },
                    "expected_sha256": {
                        "type": "string",
                        "description": "The sha256 returned by read_file.",
                    },
                },
                "required": ["path", "content"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": (
                "Run a local program with an argv array and no shell. It runs as "
                "the owner's user and is not sandboxed. A read-only command the "
                "policy trusts (ls, cat, wc, git status, or a curl GET of public "
                "data) runs immediately and needs no confirmation. Anything else "
                "returns a PENDING id and runs nothing: after the user confirms, "
                "call confirm_action on the next turn. Do not read credentials or "
                "run destructive commands unless the user explicitly asked for "
                "that exact action."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "argv": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": 64,
                    },
                    "cwd": {
                        "type": "string",
                        "description": "Directory; default the configured workdir.",
                    },
                },
                "required": ["argv"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "confirm_action",
            "description": (
                "Execute the pending file write or command identified by "
                "pending_id, only after the user's current message is an "
                "explicit confirmation. Call it on the turn after the pending "
                "id was returned."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "pending_id": {
                        "type": "string",
                        "description": "The token shown in the PENDING message.",
                    }
                },
                "required": ["pending_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gold_price",
            "description": (
                "Read the configured gold price, how much it moved over the "
                "short window and the day, and the alert rules. Use it when the "
                "user asks about the gold price or whether it moved sharply."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "weather_forecast",
            "description": (
                "Read a forecast for today and tomorrow: rain or snow, "
                "precipitation probability, the temperature trend and any "
                "umbrella or clothing advice. Use it when the user asks about "
                "the weather, whether to take an umbrella, or what to wear. "
                "Pass `location` whenever the user names a place (including a "
                "place they have asked you to remember): without it the "
                "configured default is used, which may be a different city. "
                "When you pass coordinates, pass `location` too — the readable "
                "name from the phone address or the owner's words — or the "
                "report will be headed by raw numbers."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {
                        "type": "string",
                        "description": (
                            "Place name to forecast for, e.g. 武汉 or 上海. "
                            "Omit to use the configured default."
                        ),
                    },
                    "latitude": {
                        "type": "number",
                        "description": "Latitude, when the owner gave coordinates.",
                    },
                    "longitude": {
                        "type": "number",
                        "description": "Longitude, when the owner gave coordinates.",
                    },
                },
                "additionalProperties": False,
            },
        },
    },
]

TOOL_SCHEMAS.append(
    {
        "type": "function",
        "function": {
            "name": "notify_user",
            "description": (
                "Send the owner a notification on their phone. Use it for a "
                "proactive reminder or a result they asked to be told about, "
                "not for every reply. Keep the title short and the body to one "
                "or two sentences."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string",
                        "description": "Short notification title.",
                    },
                    "body": {
                        "type": "string",
                        "description": "The message, one or two sentences.",
                    },
                },
                "required": ["title"],
                "additionalProperties": False,
            },
        },
    }
)

# Phone tools are defined next to their formatting in ``phone_tools``; the skill
# registry decides whether they are offered at all, so the list stays complete
# here and the filter lives in one place.
TOOL_SCHEMAS.extend(PHONE_TOOL_SCHEMAS)
# Mail is read-only: searching and opening what the cache already holds. Sending
# stays behind a route the owner triggers, so there is no mail write tool.
TOOL_SCHEMAS.extend(MAIL_TOOL_SCHEMAS)


def tool_schemas(
    *, task_management: bool = True, local_tools: bool = True
) -> list[dict[str, Any]]:
    """Tool schemas for a turn.

    A task run must not create more tasks or run local side effects, so both
    groups are left out of scheduled turns; that removes the recursive-schedule
    and unattended-command failure modes instead of asking the model to behave.
    """
    selected = list(TOOL_SCHEMAS)
    if not task_management:
        selected = [
            schema
            for schema in selected
            if schema["function"]["name"] not in TASK_MANAGEMENT_TOOLS
        ]
    if not local_tools:
        selected = [
            schema
            for schema in selected
            if schema["function"]["name"] not in LOCAL_TOOLS
        ]
    return selected


class ToolBox(PhoneToolMixin, MailToolMixin):
    def __init__(
        self,
        *,
        search: SearchProvider,
        index: IndexClient | None,
        memory: MemoryStore | None,
        scheduler: AssistantScheduler | None,
        http: httpx.AsyncClient,
        tasks_enabled: bool = True,
        max_output_chars: int = 4000,
        fetch_timeout_seconds: float = 20.0,
        local: LocalExecutor | None = None,
        news: NewsGateway | None = None,
        weather: WeatherService | None = None,
        gold: GoldWatch | None = None,
        phone: PhoneGateway | None = None,
        mail: MailGateway | None = None,
        projects: ProjectBoard | None = None,
        projects_owner: Callable[[], Awaitable[str]] | None = None,
        notifier: Notifier | None = None,
        timezone: ZoneInfo | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.search = search
        self.index = index
        self.memory = memory
        self.scheduler = scheduler
        self.http = http
        self.tasks_enabled = tasks_enabled
        self.max_output_chars = max_output_chars
        self.fetch_timeout_seconds = fetch_timeout_seconds
        self.local = local
        self.news = news
        self.weather = weather
        self.gold = gold
        self.phone = phone
        self.mail = mail
        self.projects = projects
        self.projects_owner = projects_owner
        self.notifier = notifier
        self.timezone = timezone or ZoneInfo("UTC")
        # `timezone` here is the ZoneInfo argument above, not the
        # datetime.timezone module it shadows. UTC is the same object as
        # timezone.utc but, being a separate name, cannot be captured by the
        # argument; `datetime.now(timezone.utc)` used to raise
        # AttributeError: 'zoneinfo.ZoneInfo' object has no attribute 'utc'
        # on the first tool that needed the clock.
        self.clock = clock or (lambda: datetime.now(UTC))

    @property
    def has_news_tools(self) -> bool:
        return self.news is not None

    @property
    def has_weather(self) -> bool:
        return self.weather is not None

    @property
    def has_gold(self) -> bool:
        return self.gold is not None

    @property
    def has_local_tools(self) -> bool:
        return self.local is not None

    @property
    def has_notifier(self) -> bool:
        return self.notifier is not None

    def schemas(
        self, *, task_management: bool = True, local_tools: bool = True
    ) -> list[dict[str, Any]]:
        selected = tool_schemas(
            task_management=task_management,
            local_tools=local_tools and self.has_local_tools,
        )
        if self.local is not None:
            if not self.local.has_files:
                selected = [
                    schema
                    for schema in selected
                    if schema["function"]["name"] not in LOCAL_FILE_TOOLS
                ]
            if not self.local.has_commands:
                selected = [
                    schema
                    for schema in selected
                    if schema["function"]["name"] not in LOCAL_COMMAND_TOOLS
                ]
        if self.projects is None or self.projects_owner is None:
            selected = [
                schema
                for schema in selected
                if schema["function"]["name"] not in PROJECT_TOOLS
            ]
        return selected

    def begin_turn(self, conversation_id: str, user_message: str) -> None:
        if self.local is not None:
            self.local.begin_turn(conversation_id, user_message)

    def pending_summary(self, conversation_id: str) -> str:
        return self.local.pending_summary(conversation_id) if self.local else ""

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        conversation_id: str,
        allow_task_management: bool = True,
        allow_local: bool = True,
    ) -> str:
        try:
            if name in TASK_MANAGEMENT_TOOLS and not allow_task_management:
                raise ToolError(
                    "scheduled tasks cannot be managed from inside a task run"
                )
            if name in LOCAL_TOOLS:
                if not allow_local:
                    raise ToolError(
                        "local file and command tools are unavailable in a task run"
                    )
                if self.local is None:
                    raise ToolError("local file and command tools are disabled")
            if name == "web_search":
                output = await self._web_search(arguments)
            elif name == "fetch_page":
                output = await self._fetch_page(arguments)
            elif name == "weather_forecast":
                output = await self._weather_forecast(arguments)
            elif name == "gold_price":
                output = await self._gold_price()
            elif name == "search_documents":
                output = await self._search_documents(arguments)
            elif name == "read_document":
                output = await self._read_document(arguments)
            elif name == "remember":
                output = await self._remember(arguments, conversation_id)
            elif name == "schedule_task":
                output = await self._schedule_task(arguments)
            elif name == "list_tasks":
                output = self._list_tasks()
            elif name == "cancel_task":
                output = await self._cancel_task(arguments)
            elif name == "list_projects":
                output = await self._list_projects()
            elif name == "list_project_tasks":
                output = await self._list_project_tasks(arguments)
            elif name == "read_project_task":
                output = await self._read_project_task(arguments)
            elif name in NEWS_TOOLS:
                output = await self._news_tool(name, arguments)
            elif name == "list_files":
                output = await self._list_files(arguments, conversation_id)
            elif name == "read_file":
                output = await self._read_file(arguments, conversation_id)
            elif name == "write_file":
                output = await self._write_file(arguments, conversation_id)
            elif name == "run_command":
                output = await self._run_command(arguments, conversation_id)
            elif name == "confirm_action":
                output = await self._confirm_action(arguments, conversation_id)
            elif name in PHONE_TOOLS:
                output = await self._phone_tool(name, arguments)
            elif name in MAIL_READ_TOOLS:
                output = await self._mail_tool(name, arguments)
            elif name == "notify_user":
                output = await self._notify_user(arguments)
            else:
                raise ToolError(f"unknown tool: {name}")
        except (ToolError, LocalToolError, PhoneToolError, MailToolError) as exc:
            return f"ERROR: {exc}"
        except Exception as exc:  # noqa: BLE001 - a tool must not break the turn
            logger.exception("assistant tool %s failed", name)
            return f"ERROR: {type(exc).__name__}: {exc}"
        return _truncate(output, self.max_output_chars)

    # -- web -------------------------------------------------------------

    async def _web_search(self, arguments: dict[str, Any]) -> str:
        query = str(arguments.get("query") or "").strip()
        if not query:
            raise ToolError("web_search requires a non-empty query")
        limit = _as_int(arguments.get("limit"), default=5, minimum=1, maximum=10)
        results = await self.search.search(query, limit)
        if not results:
            raise ToolError("the search returned no results")
        lines = []
        for index, result in enumerate(results, start=1):
            lines.append(f"{index}. {result.title}")
            lines.append(f"   {result.url}")
            lines.append(f"   {result.snippet}")
        return "\n".join(lines)

    async def _gold_price(self) -> str:
        if self.gold is None:
            raise ToolError("gold is disabled")
        try:
            run = await self.gold.run_now()
        except Exception as exc:  # noqa: BLE001 - report a source failure as text
            raise ToolError(f"gold check failed: {type(exc).__name__}") from exc
        if run.status == "error":
            raise ToolError(run.error or "gold check failed")
        if run.status == "disabled":
            raise ToolError(run.error or "gold is disabled")
        return run.message

    async def _weather_forecast(self, arguments: dict[str, Any]) -> str:
        if self.weather is None:
            raise ToolError("weather is disabled")
        location = str(arguments.get("location") or "").strip()
        try:
            check = await self.weather.check(
                location=location,
                latitude=_as_float(arguments.get("latitude")),
                longitude=_as_float(arguments.get("longitude")),
            )
        except WeatherError as exc:
            raise ToolError(str(exc)) from exc
        return check.message

    async def _fetch_page(self, arguments: dict[str, Any]) -> str:
        url = str(arguments.get("url") or "").strip()
        if not url:
            raise ToolError("fetch_page requires a url")
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            await assert_public_url(current)
            try:
                response = await self.http.get(
                    current,
                    headers={"User-Agent": FETCH_USER_AGENT},
                    timeout=self.fetch_timeout_seconds,
                    follow_redirects=False,
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                raise ToolError(f"fetch failed: {type(exc).__name__}") from exc
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location")
                if not location:
                    raise ToolError("redirect without a location")
                current = urljoin(current, location)
                continue
            if response.status_code >= 400:
                raise ToolError(f"fetch returned HTTP {response.status_code}")
            if len(response.content) > MAX_FETCH_BYTES:
                raise ToolError("page is larger than 2 MB")
            content_type = response.headers.get("content-type", "")
            if not any(
                marker in content_type
                for marker in ("text/html", "text/plain", "application/xhtml", "text/xml")
            ):
                raise ToolError(f"unsupported content type: {content_type or 'unknown'}")
            text = _html_to_text(response.text)
            if not text:
                raise ToolError("the page had no readable text")
            return text
        raise ToolError("too many redirects")

    # -- local documents -------------------------------------------------

    async def _search_documents(self, arguments: dict[str, Any]) -> str:
        if self.index is None:
            raise ToolError(
                "the local index is disabled; set assistant.index.enabled to use it"
            )
        queries = [
            str(item).strip()
            for item in (arguments.get("queries") or [])
            if str(item).strip()
        ][:4]
        query = str(arguments.get("query") or "").strip()
        if query:
            queries.insert(0, query)
        if not queries:
            raise ToolError("search_documents requires a non-empty query")
        limit = _as_int(arguments.get("limit"), default=8, minimum=1, maximum=20)
        try:
            hits = await self.index.search_many(queries, limit=limit)
        except IndexUnavailable as exc:
            raise ToolError(str(exc)) from exc
        if not hits:
            # "Not found" and "does not exist" are different claims, and the
            # owner's memory is not exhaustive. Say so here, where the model
            # reads it, because a bare "no match" becomes "there is no such
            # fact" in the reply.
            return (
                "No local document matched those queries. That is not evidence "
                "the fact does not exist: the note may use different words. Try "
                "one or two keywords the owner would have used (a name, a place, "
                "a verb), and if nothing matches, say you could not find it "
                "rather than that it was never recorded."
            )
        lines: list[str] = []
        if any(hit.loose for hit in hits):
            lines.append(
                "(no document repeated the exact wording; these are keyword "
                "matches, so a snippet may be about something else)"
            )
        for index, hit in enumerate(hits, start=1):
            heading = f" — {hit.heading}" if hit.heading else ""
            stale = "" if hit.fresh else " (changed since indexing; read it before quoting)"
            lines.append(
                f"{index}. {hit.path}:{hit.start_line}-{hit.end_line}{heading}"
                f" (modified {hit.mtime}){stale}"
            )
            lines.append(f"   {hit.snippet}")
            if hit.also_at:
                lines.append(f"   also at: {', '.join(hit.also_at)}")
        return "\n".join(lines)

    async def _read_document(self, arguments: dict[str, Any]) -> str:
        if self.index is None:
            raise ToolError(
                "the local index is disabled; set assistant.index.enabled to use it"
            )
        path = str(arguments.get("path") or "").strip()
        if not path:
            raise ToolError("read_document requires a path")
        from_line = _as_int(arguments.get("from_line"), default=1, minimum=1, maximum=100000)
        lines = arguments.get("lines")
        try:
            document = await self.index.read(
                path,
                from_line=from_line,
                # Always a window: an omitted ``lines`` used to read to the end
                # of the file, which is the one way a single tool call could
                # flood the context. The header says when the window is partial.
                lines=_as_int(lines, default=200, minimum=1, maximum=200),
            )
        except IndexUnavailable as exc:
            raise ToolError(str(exc)) from exc
        text = str(document.get("text") or "")
        if not text.strip():
            return f"{path}: no readable text"
        start = int(document.get("from_line") or from_line)
        total = int(document.get("total_lines") or 0)
        end = start + text.count(chr(10))
        header = f"{path} lines {start}-{end} of {total}"
        if end < total:
            header += " (partial: pass from_line to continue, do not assume the rest)"
        if document.get("fresh") is False:
            header += " (reindexed just now)"
        return f"{header}\n\n{text}"

    # -- local files and commands ---------------------------------------

    def _local(self) -> LocalExecutor:
        if self.local is None:
            raise ToolError("local file and command tools are disabled")
        return self.local

    async def _list_files(
        self, arguments: dict[str, Any], conversation_id: str
    ) -> str:
        outcome = await self._local().execute(
            ListFiles(path=str(arguments.get("path") or ".")),
            conversation_id=conversation_id,
        )
        return outcome.text

    async def _read_file(
        self, arguments: dict[str, Any], conversation_id: str
    ) -> str:
        raw_path = str(arguments.get("path") or "").strip()
        if not raw_path:
            raise ToolError("read_file requires a path")
        start = _as_int(arguments.get("start_line"), default=1, minimum=1, maximum=1_000_000)
        max_lines = _as_int(
            arguments.get("max_lines"), default=400, minimum=1, maximum=2000
        )
        outcome = await self._local().execute(
            ReadFile(path=raw_path, start_line=start, max_lines=max_lines),
            conversation_id=conversation_id,
        )
        return outcome.text

    async def _write_file(
        self, arguments: dict[str, Any], conversation_id: str
    ) -> str:
        raw_path = str(arguments.get("path") or "").strip()
        if not raw_path:
            raise ToolError("write_file requires a path")
        content = arguments.get("content")
        if not isinstance(content, str):
            raise ToolError("write_file requires string content")
        mode = str(arguments.get("mode") or "create").strip().lower()
        expected = str(arguments.get("expected_sha256") or "").strip()
        outcome = await self._local().execute(
            WriteFile(
                path=raw_path,
                content=content,
                mode=mode,
                expected_sha256=expected,
            ),
            conversation_id=conversation_id,
        )
        return outcome.text

    async def _run_command(
        self, arguments: dict[str, Any], conversation_id: str
    ) -> str:
        outcome = await self._local().execute(
            RunCommand(
                argv=arguments.get("argv"),
                cwd=str(arguments.get("cwd") or ""),
            ),
            conversation_id=conversation_id,
        )
        return outcome.text

    async def _confirm_action(
        self, arguments: dict[str, Any], conversation_id: str
    ) -> str:
        pending_id = str(arguments.get("pending_id") or "").strip()
        if not pending_id:
            raise ToolError("confirm_action requires pending_id")
        return await self._local().confirm(conversation_id, pending_id)

    # -- memory ----------------------------------------------------------

    async def _remember(self, arguments: dict[str, Any], conversation_id: str) -> str:
        if self.memory is None:
            raise ToolError("memory is disabled")
        category = str(arguments.get("category") or "").strip()
        text = str(arguments.get("text") or "").strip()
        if not text:
            raise ToolError("remember requires text")
        added = self.memory.append(
            category, text, source=f"chat:{conversation_id}"
        )
        if added:
            # Index the note now: the daemon sweeps every five minutes, and the
            # next question arrives sooner than that. A failure here must not
            # undo the write — the sweep will pick it up.
            await self._reindex_memory(category)
        return "Remembered." if added else "That fact is already in memory."

    async def _reindex_memory(self, *categories: str) -> None:
        if self.index is None or self.memory is None:
            return
        for category in categories:
            path = self.memory.root / f"{category}.md"
            try:
                await self.index.reindex(path)
            except Exception:  # noqa: BLE001 - the sweep is the backstop
                logger.warning("reindexing %s failed", path, exc_info=True)

    # -- scheduled tasks -------------------------------------------------

    async def _schedule_task(self, arguments: dict[str, Any]) -> str:
        scheduler = self._scheduler()
        try:
            task, next_run = await scheduler.create_task(
                title=str(arguments.get("title") or ""),
                schedule=str(arguments.get("schedule") or ""),
                prompt=str(arguments.get("prompt") or ""),
                webhook=str(arguments.get("webhook") or ""),
            )
        except TaskDefinitionError as exc:
            raise ToolError(str(exc)) from exc
        return (
            f"Created task {task.id} ({task.title}) with schedule '{task.schedule}'."
            f" Next run: {next_run or 'pending'}. Tell the user the id so they can"
            " cancel it later."
        )

    def _list_tasks(self) -> str:
        scheduler = self._scheduler()
        if not scheduler.tasks:
            return "No scheduled tasks."
        lines = []
        for task in scheduler.tasks:
            state = scheduler.state_for(task.id)
            lines.append(
                f"- {task.id} · {task.title} · {task.schedule}"
                f" · next {state.get('next_run') or 'disabled'}"
                f" · last {state.get('last_status') or 'never'}"
            )
        return "\n".join(lines)

    # -- the owner's task board -----------------------------------------

    async def _project_owner(self) -> str:
        if self.projects is None or self.projects_owner is None:
            raise ToolError("project tools are disabled")
        return await self.projects_owner()

    @staticmethod
    def _match_project(rows: list[Any], ref: str) -> Any:
        wanted = ref.strip().lower()
        for row in rows:
            if (row.identifier or "").lower() == wanted:
                return row
        for row in rows:
            if row.name.lower() == wanted:
                return row
        liked = [row for row in rows if wanted in row.name.lower()]
        if len(liked) == 1:
            return liked[0]
        if not liked:
            known = ", ".join(f"{r.identifier or '-'} ({r.name})" for r in rows)
            raise ToolError(f"no project matches {ref!r}; known: {known}")
        raise ToolError(
            "project name is ambiguous: " + ", ".join(r.name for r in liked)
        )

    async def _list_projects(self) -> str:
        owner = await self._project_owner()
        rows = (await self.projects.list_projects(owner)).projects
        if not rows:
            return "No projects."
        lines = [f"{len(rows)} projects"]
        for row in sorted(rows, key=lambda r: ((r.identifier or "zz"), r.name)):
            lines.append(
                f"{row.identifier or '-':>6}  {row.name}  "
                f"[{row.kind}, {row.status}]  "
                f"open {row.open_tasks}  done {row.done_tasks}"
            )
        return "\n".join(lines)

    async def _list_project_tasks(self, arguments: dict[str, Any]) -> str:
        owner = await self._project_owner()
        state = str(arguments.get("state") or "open").lower()
        if state not in {"open", "done", "all"}:
            raise ToolError("state must be open, done or all")
        limit = int(arguments.get("limit") or 50)
        limit = max(1, min(limit, 200))
        project_id = None
        project_ref = str(arguments.get("project") or "").strip()
        if project_ref:
            rows = (await self.projects.list_projects(owner, include_archived=True)).projects
            # ProjectView.id is a string; the service is typed on UUID.
            project_id = uuid.UUID(self._match_project(rows, project_ref).id)
        priority = arguments.get("priority") or None
        labels = [str(item) for item in (arguments.get("label") or [])]
        search = arguments.get("search") or None
        page = await self.projects.list_tasks(
            owner,
            project_id=project_id,
            open_only=state == "open",
            done_only=state == "done",
            labels=labels,
            priority=priority,
            search=search,
            limit=limit,
        )
        if not page.tasks:
            return "No matching tasks."
        lines = [f"{page.total} matching tasks, showing {len(page.tasks)}"]
        for task in page.tasks:
            line = f"{task.key:<8} {task.status:<6} "
            if task.priority != "none":
                line += f"[{task.priority}] "
            line += task.title
            if not project_ref:
                line += f"  ({task.project_name})"
            if task.labels:
                line += "  +" + " +".join(label.name for label in task.labels)
            if task.due_on and task.status != "done":
                line += f"  (due {task.due_on})"
            lines.append(line)
        return "\n".join(lines)

    async def _read_project_task(self, arguments: dict[str, Any]) -> str:
        owner = await self._project_owner()
        ref = str(arguments.get("ref") or "").strip()
        if not ref:
            raise ToolError("read_project_task requires a ref")
        task = await self.projects.resolve_task(owner, ref)
        lines = [
            f"{task.key}  {task.title}",
            f"project: {task.project_name} ({task.project_identifier or '-'})",
            f"status: {task.status}  priority: {task.priority}",
        ]
        if task.due_on:
            lines.append(f"due: {task.due_on}")
        if task.completed_at:
            lines.append(f"completed: {task.completed_at}")
        if task.labels:
            lines.append("labels: " + ", ".join(label.name for label in task.labels))
        if task.notes:
            lines.extend(["", task.notes])
        for comment in task.comments:
            lines.extend(["", f"--- {comment.created_at}", comment.body])
        return "\n".join(lines)

    async def _cancel_task(self, arguments: dict[str, Any]) -> str:
        scheduler = self._scheduler()
        task_id = str(arguments.get("id") or "").strip()
        if not task_id:
            raise ToolError("cancel_task requires an id")
        removed = await scheduler.delete_task(task_id)
        if not removed:
            raise ToolError(f"no scheduled task with id {task_id}")
        return f"Cancelled task {task_id}."

    # -- news ------------------------------------------------------------

    async def _news_tool(self, name: str, arguments: dict[str, Any]) -> str:
        gateway = self.news
        if gateway is None:
            raise ToolError("the news pipeline is disabled")
        run_id = str(arguments.get("run_id") or "").strip()

        if name == "news_status":
            status = await gateway.status()
            return "\n".join(
                [
                    f"ready: {status.get('ready')} (model {status.get('llm') or 'none'})",
                    f"search: {status.get('search') or 'disabled'}",
                    f"events: {status.get('events')}",
                    f"runs: {status.get('runs')}",
                    f"active run: {status.get('active_run') or 'none'}",
                ]
            )
        if name == "news_run":
            started = await gateway.start()
            return (
                f"Started news run {started.get('run_id')} (status "
                f"{started.get('status')}). It continues in the background; use "
                "news_run_status to follow its stages."
            )
        if name == "news_run_status":
            run = await gateway.run(run_id)
            stages = ", ".join(
                f"{stage.get('name')}={stage.get('status')}"
                + (f"({stage.get('count')})" if stage.get("count") is not None else "")
                for stage in run.get("stages") or []
            )
            stats = ", ".join(f"{key}={value}" for key, value in (run.get("stats") or {}).items())
            lines = [
                f"run {run.get('id')}: {run.get('status')}",
                f"stages: {stages}",
            ]
            if stats:
                lines.append(f"stats: {stats}")
            if run.get("error"):
                lines.append(f"error: {run['error']}")
            return "\n".join(lines)
        if name == "news_drafts":
            drafts = await gateway.drafts(run_id)
            if not drafts:
                return "That run produced no drafts."
            lines = [
                f"- {entry.get('event_id')}: {entry.get('title')} "
                f"(revision {entry.get('revision')}, {entry.get('sources')} sources, "
                f"review {entry.get('review_status') or 'unknown'})"
                for entry in drafts
            ]
            return "\n".join(lines)
        if name == "news_read_draft":
            event_id = str(arguments.get("event_id") or "").strip()
            if not event_id:
                raise ToolError("news_read_draft requires an event_id")
            return await gateway.draft(run_id, event_id)
        raise ToolError(f"unknown news tool: {name}")

    async def _notify_user(self, arguments: dict[str, Any]) -> str:
        if self.notifier is None:
            raise ToolError("push notifications are disabled")
        title = str(arguments.get("title") or "").strip()
        if not title:
            raise ToolError("notify_user requires a title")
        body = str(arguments.get("body") or "").strip()
        await self.notifier.notify(title=title, body=body)
        return f"Sent the notification \"{title}\"."

    def _scheduler(self) -> AssistantScheduler:
        if self.scheduler is None or not self.tasks_enabled:
            raise ToolError("scheduled tasks are disabled in the configuration")
        return self.scheduler


async def assert_public_url(url: str) -> None:
    """Reject non-public targets before a request leaves the process.

    This is a best-effort SSRF guard: literal addresses and DNS results are
    checked, which covers the obvious cases. It cannot defeat DNS rebinding, and
    the assistant is a single-user local service, not a public proxy.
    """
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise ToolError("only http and https URLs are allowed")
    host = parsed.hostname
    if not host:
        raise ToolError("the URL has no host")
    if host.lower() in {"localhost"} or host.lower().endswith(".localhost"):
        raise ToolError("localhost is not reachable")
    addresses = await _resolve(host)
    for address in addresses:
        candidate = ipaddress.ip_address(address.split("%", 1)[0])
        if (
            candidate.is_private
            or candidate.is_loopback
            or candidate.is_link_local
            or candidate.is_multicast
            or candidate.is_reserved
            or candidate.is_unspecified
        ):
            raise ToolError(f"{host} resolves to a non-public address")


async def _resolve(host: str) -> set[str]:
    try:
        return {str(ipaddress.ip_address(host))}
    except ValueError:
        pass
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
    except socket.gaierror as exc:
        raise ToolError(f"cannot resolve {host}") from exc
    return {info[4][0] for info in infos}


def _html_to_text(value: str) -> str:
    text = _SCRIPT.sub(" ", value)
    text = _COMMENT.sub(" ", text)
    text = re.sub(r"<(br|/p|/div|/li|/h[1-6])\b[^>]*>", "\n", text, flags=re.IGNORECASE)
    text = _TAG.sub(" ", text)
    text = html.unescape(text)
    text = _SPACE.sub(" ", text)
    lines = [line.strip() for line in text.splitlines()]
    text = "\n".join(line for line in lines if line)
    return _BLANK_LINES.sub("\n\n", text).strip()


def _as_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


def _as_float(value: Any) -> float | None:
    """Optional float argument; None means "not given"."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 20].rstrip() + "\n… (truncated)"


def parse_arguments(raw: str) -> tuple[dict[str, Any], str]:
    """Parse tool arguments, returning ``(arguments, error)``."""
    if not raw.strip():
        return {}, ""
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        return {}, f"arguments are not valid JSON: {exc.msg}"
    if not isinstance(value, dict):
        return {}, "arguments must be a JSON object"
    return value, ""
