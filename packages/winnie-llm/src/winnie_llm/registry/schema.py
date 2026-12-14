"""Admin-managed AI supplier registry and the features that use it.

The registry is deliberately small: a supplier owns endpoints and a model
catalog, a virtual model names one supplier model under a stable alias, and a
binding says which virtual model serves a feature. Gateway routes are the
endpoints with ``gateway: true``; internal jobs (assistant chat, translation,
minutes, ASR) resolve the endpoint named by their binding at call time.

A binding may still name ``vendor`` + ``model`` directly. That is the shape a
version 7 file and the pre-virtual console used; it stays supported so an API
caller written against it keeps working, but the console binds through a
virtual model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urlparse
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from winnie_llm.asr.config import VolcengineASRConfig
from winnie_llm.runtime import ModelRuntimeConfig

IntegrationKind = Literal["openai", "anthropic", "volcengine_asr", "fake"]

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")

# A model id travels in a JSON body, not in a URL, so it may keep the shape a
# supplier uses: ``deepseek-v4.1-flash``, ``meta-llama/Llama-3-70B``,
# ``gpt-5.6-sol``. The gateway only ever compares it for equality.
_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$")

# A gateway route is a path prefix under the API root, so these names would
# collide with the host's own endpoints.
_RESERVED_NAMES = frozenset(
    {
        "api",
        "healthz",
        "news",
        "readyz",
        "routes",
        "admin",
        "docs",
        "openapi.json",
    }
)


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class FeatureSpec:
    key: str
    label: str
    description: str
    kinds: tuple[IntegrationKind, ...]
    requires_model: bool
    # Whether this capability benefits from a chain of thought: True states it,
    # False turns it off, and None (the default) says nothing and leaves the
    # supplier's own behaviour alone. Silence matters — a supplier that is not
    # DeepSeek may reject a field it does not know, so only a capability that
    # needs the switch sends it. The news stages turn it off because they
    # extract a record, write 200-300 characters and check one draft; a model
    # that thinks by default spends the output budget doing that instead.
    thinking: bool | None = None


FEATURES: tuple[FeatureSpec, ...] = (
    FeatureSpec(
        key="assistant.chat",
        label="Assistant chat",
        description="The model behind the assistant's replies and tool calls.",
        kinds=("openai", "fake"),
        requires_model=True,
    ),
    FeatureSpec(
        key="meetings.transcribe",
        label="Meeting transcription",
        description="Speech-to-text for uploaded and live meeting audio.",
        kinds=("volcengine_asr", "fake"),
        requires_model=False,
    ),
    FeatureSpec(
        key="meetings.translate",
        label="Meeting translation",
        description="Translates non-local transcript segments into the meeting language.",
        kinds=("openai", "fake"),
        requires_model=True,
    ),
    FeatureSpec(
        key="meetings.summarize",
        label="Meeting minutes",
        description="Turns a transcript into structured minutes, decisions and action items.",
        kinds=("openai", "fake"),
        requires_model=True,
        # Structured extraction, like the news stages: the JSON is what the
        # caller wants, and on 2026-12-14 a chain of thought took 3.6k of the
        # 4096-token budget, cutting a 5-minute meeting's minutes mid-JSON.
        thinking=False,
    ),
    FeatureSpec(
        key="news.extract",
        label="News extraction",
        description=(
            "Extracts facts and event cards from one news item, and reviews the "
            "gray-zone candidate matches that scoring could not decide."
        ),
        kinds=("openai", "fake"),
        requires_model=True,
        thinking=False,
    ),
    FeatureSpec(
        key="news.write",
        label="News writing",
        description="Writes one publishable draft from an event's coverage.",
        kinds=("openai", "fake"),
        requires_model=True,
        thinking=False,
    ),
    FeatureSpec(
        key="news.review",
        label="News review",
        description="Checks a draft against the material it was written from.",
        kinds=("openai", "fake"),
        requires_model=True,
        thinking=False,
    ),
)

FEATURE_BY_KEY: dict[str, FeatureSpec] = {feature.key: feature for feature in FEATURES}


@dataclass(frozen=True)
class KindSpec:
    kind: IntegrationKind
    label: str
    description: str
    gateway: bool
    requires_base_url: bool


KINDS: tuple[KindSpec, ...] = (
    KindSpec(
        kind="openai",
        label="OpenAI-compatible",
        description=(
            "A /chat/completions endpoint. Exposed as a gateway route and usable "
            "by the assistant, translation and minutes."
        ),
        gateway=True,
        requires_base_url=True,
    ),
    KindSpec(
        kind="anthropic",
        label="Anthropic",
        description=(
            "An Anthropic Messages endpoint. Exposed as a gateway route; internal "
            "jobs use OpenAI-compatible integrations."
        ),
        gateway=True,
        requires_base_url=True,
    ),
    KindSpec(
        kind="volcengine_asr",
        label="Volcengine Doubao ASR",
        description="Doubao speech-to-text for recorded and streaming meeting audio.",
        gateway=False,
        requires_base_url=True,
    ),
    KindSpec(
        kind="fake",
        label="Deterministic fake",
        description="Offline providers for tests and demos. They never call a vendor.",
        gateway=False,
        requires_base_url=False,
    ),
)

KIND_BY_KEY: dict[str, KindSpec] = {kind.kind: kind for kind in KINDS}


_VENDOR_LABELS = {
    "anthropic": "Anthropic",
    "deepseek": "DeepSeek",
    "fake": "Deterministic fake",
    "openai": "OpenAI",
    "qwen": "Qwen",
    "volcengine": "Volcengine",
}

_VENDOR_HOSTS = (
    ("deepseek", "deepseek"),
    ("openai", "openai"),
    ("anthropic", "anthropic"),
    ("dashscope", "qwen"),
    ("qwen", "qwen"),
    ("volcengine", "volcengine"),
    ("bytedance", "volcengine"),
)


def vendor_label_for(vendor_id: str) -> str:
    return _VENDOR_LABELS.get(vendor_id, vendor_id.replace("-", " ").title())


def infer_vendor(name: str, base_url: str = "") -> str:
    """Group protocol/role records under the supplier they belong to."""
    host = (urlparse(base_url).hostname or "").lower()
    for needle, vendor in _VENDOR_HOSTS:
        if needle in host:
            return vendor

    slug = name.strip().lower()
    for suffix in ("-openai", "-anthropic", "-asr"):
        if slug.endswith(suffix):
            slug = slug[: -len(suffix)]
            break
    for vendor in _VENDOR_LABELS:
        if slug == vendor:
            return vendor
    if slug.startswith("internal"):
        return "internal"
    cleaned = re.sub(r"[^a-z0-9-]+", "-", slug).strip("-")
    return cleaned or "custom"


def _validate_name(value: str) -> str:
    name = value.strip()
    if not _NAME_RE.fullmatch(name):
        raise ValueError(
            "name must be lowercase letters, digits and dashes, start with a "
            "letter or digit, and be at most 63 characters"
        )
    if name in _RESERVED_NAMES:
        raise ValueError(f"name {name!r} is reserved by the API")
    return name


def _validate_url(value: str, *, kind: IntegrationKind) -> str:
    url = value.strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("base_url must be an absolute http(s) URL")
    if kind == "fake":
        raise ValueError("fake integrations do not use a base_url")
    return url


def _normalize_options(kind: IntegrationKind, options: dict[str, Any]) -> dict[str, Any]:
    if kind != "volcengine_asr":
        if options:
            raise ValueError(f"{kind} integrations do not accept options")
        return {}
    if "base_url" in options:
        raise ValueError("set base_url on the integration, not in options")
    # Reuse the capability's own model so types, ranges and defaults stay in
    # one place instead of being copied into the admin layer.
    validated = VolcengineASRConfig.model_validate(
        {"base_url": "https://placeholder.invalid", **options}
    )
    normalized = validated.model_dump()
    normalized.pop("base_url", None)
    return normalized


class ModelRecord(BaseModel):
    """One model id a supplier offers, with the metadata the console shows."""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str = ""
    owned_by: str = ""
    created: int | None = None
    context_window: int | None = Field(default=None, ge=1)
    max_output_tokens: int | None = Field(default=None, ge=1)
    notes: str = ""

    @field_validator("id", "label", "owned_by", "notes")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not value:
            raise ValueError("model id is required")
        if len(value) > 128:
            raise ValueError("model id must be at most 128 characters")
        return value

    @model_validator(mode="after")
    def _label(self) -> ModelRecord:
        if not self.label:
            self.label = self.id
        return self


class VendorDraft(BaseModel):
    """A supplier grouping endpoint integrations and the models they offer."""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str = ""
    models: list[ModelRecord] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        name = value.strip()
        if not _NAME_RE.fullmatch(name):
            raise ValueError(
                "vendor id must be lowercase letters, digits and dashes, start "
                "with a letter or digit, and be at most 63 characters"
            )
        return name

    @field_validator("label")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _models(self) -> VendorDraft:
        seen: set[str] = set()
        for model in self.models:
            if model.id in seen:
                raise ValueError(f"duplicate model id: {model.id}")
            seen.add(model.id)
        if not self.label:
            self.label = vendor_label_for(self.id)
        return self


class VendorRecord(VendorDraft):
    created_at: str = Field(default_factory=utcnow)
    updated_at: str = Field(default_factory=utcnow)
    # The supplier credential, stored with the supplier and its models. It is
    # write-only on the console API: a view reports whether one is set and its
    # last four characters, never the value. The console mirrors it into the
    # winnie-llm env file as a backup.
    api_key: str = Field(default="", repr=False)

    @field_validator("api_key")
    @classmethod
    def _strip_key(cls, value: str) -> str:
        return value.strip()


class VirtualModelDraft(BaseModel):
    """A stable name for one supplier model.

    Features bind to this name, never to the supplier model directly, so moving
    every feature that shares a role to another model is one edit here. The name
    keeps its id when the target changes; renaming it would silently unbind the
    features that use it, so the console treats the id as fixed.

    ``aliases`` are extra call names the same platform model answers to. They
    exist because a supplier renames a model between versions and clients keep
    sending the old name for a while: one platform model, several accepted
    spellings, one upstream target. An alias never has its own target — a name
    with a different target is a different platform model.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str = ""
    aliases: list[str] = Field(default_factory=list)
    vendor: str
    model: str

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        name = value.strip()
        if not _NAME_RE.fullmatch(name):
            raise ValueError(
                "virtual model id must be lowercase letters, digits and dashes, "
                "start with a letter or digit, and be at most 63 characters"
            )
        return name

    @field_validator("label", "vendor", "model")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("aliases")
    @classmethod
    def _aliases(cls, value: list[str]) -> list[str]:
        seen: list[str] = []
        for alias in value:
            name = alias.strip()
            if not name:
                raise ValueError("a model alias must not be empty")
            if not _MODEL_NAME_RE.fullmatch(name):
                raise ValueError(
                    f"model alias {name!r} must start with a letter or digit, "
                    "use only letters, digits, dot, dash, underscore, colon, "
                    "slash, at or plus, and be at most 128 characters"
                )
            if name not in seen:
                seen.append(name)
        return seen

    @model_validator(mode="after")
    def _required(self) -> VirtualModelDraft:
        if not self.vendor:
            raise ValueError("a virtual model needs a supplier")
        if not self.model:
            raise ValueError("a virtual model needs a model")
        if not self.label:
            self.label = self.id
        if self.id in self.aliases:
            raise ValueError(
                f"virtual model {self.id!r} lists its own id as an alias"
            )
        return self


class VirtualModelRecord(VirtualModelDraft):
    """A stored virtual model, with timestamps."""

    created_at: str = Field(default_factory=utcnow)
    updated_at: str = Field(default_factory=utcnow)


class IntegrationInput(BaseModel):
    """The fields a console user can change on an integration."""

    model_config = ConfigDict(extra="forbid")

    name: str
    label: str = ""
    # Supplier grouping. Store methods fill it in for older API clients; a
    # version 3 file must carry it explicitly.
    vendor: str = ""
    kind: IntegrationKind
    base_url: str = ""
    default_model: str = ""
    enabled: bool = True
    # Whether an OpenAI/Anthropic endpoint is exposed as a gateway route.
    # Internal-only endpoints keep False.
    gateway: bool = True
    options: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _validate_name(value)

    @field_validator("vendor")
    @classmethod
    def _vendor(cls, value: str) -> str:
        name = value.strip()
        if not name:
            return ""
        if not _NAME_RE.fullmatch(name):
            raise ValueError(
                "vendor must be lowercase letters, digits and dashes, start "
                "with a letter or digit, and be at most 63 characters"
            )
        return name

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, value: str, info: Any) -> str:
        # ``kind`` is declared before ``base_url``, so it is available here.
        return _validate_url(value, kind=info.data.get("kind", "openai"))

    @field_validator("label", "default_model")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _kind_fields(self) -> IntegrationInput:
        spec = KIND_BY_KEY[self.kind]
        if spec.requires_base_url and not self.base_url:
            raise ValueError(f"{spec.label} requires a base_url")
        if self.kind == "fake" and self.default_model:
            raise ValueError("fake integrations do not use a model")
        if not spec.gateway:
            self.gateway = False
        self.options = _normalize_options(self.kind, self.options)
        return self


class IntegrationRecord(IntegrationInput):
    """A stored integration, with identity and timestamps."""

    id: str = Field(default_factory=lambda: str(uuid4()))
    created_at: str = Field(default_factory=utcnow)
    updated_at: str = Field(default_factory=utcnow)


class IntegrationDraft(IntegrationInput):
    """The request body for creating or updating an integration."""


class BindingRecord(BaseModel):
    """Which model serves one feature.

    ``virtual`` names a :class:`VirtualModelRecord` and is the shape the console
    writes. ``vendor`` + ``model`` is the direct shape used before version 8 and
    kept for API callers; the two forms are mutually exclusive. A binding with
    neither is an unbound feature.

    ``integration_id`` is the v3 shape. It is kept only so a v3 file can be
    read and migrated; version 4 bindings always use ``vendor`` + ``model``.
    """

    model_config = ConfigDict(extra="forbid")

    virtual: str = ""
    vendor: str = ""
    model: str = ""
    integration_id: str | None = None
    updated_at: str = Field(default_factory=utcnow)

    @field_validator("virtual", "vendor", "model")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class BindingDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The console sends ``virtual``. ``vendor`` + ``model`` and
    # ``integration_id`` remain accepted for callers written against the older
    # API shapes; the store resolves all three to one target.
    virtual: str = ""
    vendor: str = ""
    model: str = ""
    integration_id: str | None = None

    @field_validator("virtual", "vendor", "model")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class AIState(BaseModel):
    """The whole file: suppliers, endpoints, models, aliases and bindings."""

    model_config = ConfigDict(extra="forbid")

    version: int = 8
    # Shared tuning only; a supplier's base URL belongs to an integration and
    # its key is stored on the supplier record.
    runtime: ModelRuntimeConfig = Field(default_factory=ModelRuntimeConfig)
    # Supplier -> endpoints -> models. The same vendor can contribute several
    # endpoint records (protocol/role), but it is one supplier in the console.
    vendors: list[VendorRecord] = Field(default_factory=list)
    integrations: list[IntegrationRecord] = Field(default_factory=list)
    # Stable aliases the console binds features to. Each names one supplier
    # model; the target can change without touching a single binding.
    virtual_models: list[VirtualModelRecord] = Field(default_factory=list)
    bindings: dict[str, BindingRecord] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _consistent(self) -> AIState:
        if self.version not in (1, 2, 3, 4, 5, 6, 7, 8):
            raise ValueError(f"unsupported ai settings version: {self.version}")

        vendor_ids: set[str] = set()
        for vendor in self.vendors:
            if vendor.id in vendor_ids:
                raise ValueError(f"duplicate vendor id: {vendor.id}")
            vendor_ids.add(vendor.id)

        ids: set[str] = set()
        names: set[str] = set()
        for integration in self.integrations:
            if integration.id in ids:
                raise ValueError(f"duplicate integration id: {integration.id}")
            if integration.name in names:
                raise ValueError(f"duplicate integration name: {integration.name}")
            ids.add(integration.id)
            names.add(integration.name)

        by_id = {integration.id: integration for integration in self.integrations}
        vendors_by_id = {vendor.id: vendor for vendor in self.vendors}
        virtual_by_id: dict[str, VirtualModelRecord] = {}
        for virtual in self.virtual_models:
            if virtual.id in virtual_by_id:
                raise ValueError(f"duplicate virtual model id: {virtual.id}")
            virtual_by_id[virtual.id] = virtual
            vendor = vendors_by_id.get(virtual.vendor)
            if vendor is None:
                raise ValueError(
                    f"virtual model {virtual.id!r} references missing supplier "
                    f"{virtual.vendor!r}"
                )
            # A fake supplier offers no catalog; its model id is a placeholder.
            if vendor.id != "fake" and not any(
                model.id == virtual.model for model in vendor.models
            ):
                raise ValueError(
                    f"virtual model {virtual.id!r} model {virtual.model!r} is "
                    f"not in the {vendor.id!r} model catalog"
                )
        # Every id and every alias is one call name, and two platform models
        # answering to the same name would make the gateway's answer depend on
        # file order. Refuse the file instead.
        claimed: dict[str, str] = {}
        for virtual in self.virtual_models:
            for name in (virtual.id, *virtual.aliases):
                owner = claimed.get(name)
                if owner is not None:
                    raise ValueError(
                        f"model name {name!r} is claimed by both {owner!r} and "
                        f"{virtual.id!r}"
                    )
                claimed[name] = virtual.id
        if self.version >= 3:
            for integration in self.integrations:
                if not integration.vendor:
                    raise ValueError(
                        f"integration {integration.name!r} has no vendor"
                    )
                vendor = vendors_by_id.get(integration.vendor)
                if vendor is None:
                    raise ValueError(
                        f"integration {integration.name!r} references missing "
                        f"vendor {integration.vendor!r}"
                    )
                if (
                    integration.kind != "fake"
                    and integration.default_model
                    and not any(
                        model.id == integration.default_model
                        for model in vendor.models
                    )
                ):
                    raise ValueError(
                        f"integration {integration.name!r} default_model "
                        f"{integration.default_model!r} is not in the "
                        f"{vendor.id!r} model catalog"
                    )
        for key, binding in self.bindings.items():
            feature = FEATURE_BY_KEY.get(key)
            if feature is None:
                raise ValueError(f"unknown feature in bindings: {key}")
            if self.version >= 4:
                if binding.virtual:
                    if binding.vendor or binding.model:
                        raise ValueError(
                            f"feature {key} binds to a virtual model and a "
                            "supplier model at the same time"
                        )
                    virtual = virtual_by_id.get(binding.virtual)
                    if virtual is None:
                        raise ValueError(
                            f"feature {key} references missing virtual model "
                            f"{binding.virtual!r}"
                        )
                    # The alias itself is valid; the feature still needs an
                    # enabled internal endpoint for the supplier it maps to.
                    candidates = [
                        integration
                        for integration in self.integrations
                        if integration.vendor == virtual.vendor
                        and integration.enabled
                        and not integration.gateway
                        and integration.kind in feature.kinds
                    ]
                    if not candidates:
                        raise ValueError(
                            f"feature {key} uses virtual model "
                            f"{virtual.id!r}, whose supplier "
                            f"{virtual.vendor!r} has no enabled internal "
                            "endpoint for this feature"
                        )
                    continue
                if not binding.vendor:
                    # An unbound feature is represented by an empty binding.
                    continue
                vendor = vendors_by_id.get(binding.vendor)
                if vendor is None:
                    raise ValueError(
                        f"feature {key} references missing supplier "
                        f"{binding.vendor!r}"
                    )
                if not binding.model:
                    raise ValueError(f"feature {key} needs a model")
                if vendor.id != "fake" and not any(
                    model.id == binding.model for model in vendor.models
                ):
                    raise ValueError(
                        f"feature {key} model {binding.model!r} is not in the "
                        f"{vendor.id!r} model catalog"
                    )
                candidates = [
                    integration
                    for integration in self.integrations
                    if integration.vendor == vendor.id
                    and integration.enabled
                    and not integration.gateway
                    and integration.kind in feature.kinds
                ]
                if not candidates:
                    raise ValueError(
                        f"feature {key} uses supplier {vendor.id!r}, which has no "
                        "enabled internal endpoint for this feature"
                    )
                continue

            if binding.integration_id is None:
                continue
            integration = by_id.get(binding.integration_id)
            if integration is None:
                raise ValueError(
                    f"feature {key} references missing integration {binding.integration_id}"
                )
            if integration.kind not in feature.kinds:
                raise ValueError(
                    f"feature {key} cannot use a {integration.kind} integration"
                )
            if feature.requires_model:
                model = binding.model or integration.default_model
                if integration.kind != "fake" and not model:
                    raise ValueError(f"feature {key} needs a model")
            if self.version >= 3 and binding.model:
                vendor = vendors_by_id[integration.vendor]
                if not any(model.id == binding.model for model in vendor.models):
                    raise ValueError(
                        f"feature {key} model {binding.model!r} is not in the "
                        f"{vendor.id!r} model catalog"
                    )
        return self

    def integration(self, integration_id: str) -> IntegrationRecord | None:
        for integration in self.integrations:
            if integration.id == integration_id:
                return integration
        return None

    def vendor(self, vendor_id: str) -> VendorRecord | None:
        for vendor in self.vendors:
            if vendor.id == vendor_id:
                return vendor
        return None

    def virtual_model(self, virtual_id: str) -> VirtualModelRecord | None:
        for virtual in self.virtual_models:
            if virtual.id == virtual_id:
                return virtual
        return None


@dataclass(frozen=True)
class RouteEntry:
    """A gateway route derived from an OpenAI/Anthropic integration.

    ``vendor`` is the supplier whose credential the host injects when a caller
    reaches this route: the supplier id, never a key or a variable name. It is
    here so the host does not have to re-read the registry to find out which
    credential a route needs.
    """

    name: str
    protocol: Literal["openai", "anthropic"]
    base_url: str
    vendor: str = ""


@dataclass(frozen=True)
class VendorCheck:
    """What one probe of a supplier's own API learned about its stored key.

    ``state`` is deliberately coarse, because the caller reacts differently to
    each value: ``ok`` (the supplier answered and listed its models),
    ``unauthorized`` (it answered 401/403, so the key is wrong or revoked),
    ``error`` (any other status or a transport failure), and ``unsupported``
    (this supplier has no cheap HTTP probe, e.g. a speech-only endpoint).

    ``status`` is the supplier's own HTTP status, ``None`` when the request
    never produced one. ``missing_models`` names the feature/model pairs bound
    to this supplier that its catalog no longer contains — the second question a
    key raises, after "is it accepted".
    """

    state: Literal["ok", "unauthorized", "error", "unsupported"]
    status: int | None = None
    url: str = ""
    models: int | None = None
    missing_models: tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class ResolvedProvider:
    """Everything a dynamic adapter needs to build one real provider.

    ``virtual`` names the alias the feature is bound to, or is empty for a
    direct ``vendor`` + ``model`` binding. ``vendor`` and ``model`` are always
    the concrete target, so a caller never has to follow the alias itself.
    """

    feature: str
    source: Literal["admin", "config"]
    integration_id: str | None
    integration_name: str
    vendor: str
    vendor_label: str
    kind: IntegrationKind
    base_url: str
    # The env variable the console mirrors the supplier key into. It is a
    # backup location, not a source: the registry holds the value.
    key_env: str
    model: str
    options: dict[str, Any]
    virtual: str = ""
