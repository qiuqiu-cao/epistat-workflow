"""Pluggable model execution interface with full provenance and failure-in-denominator accounting.

Separates model execution from workflow orchestration so any base model, local inference script,
LoRA adapter, or deterministic test fixture can run behind the exact same contract.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from typing import Any, Callable, Protocol
import urllib.error
import urllib.parse
import urllib.request

from . import core


# Opt-in provider registry (no external SDKs imported; network strictly disabled unless allow_network=True)
PROVIDER_DEFAULTS: dict[str, dict[str, Any]] = {
    "openai": {
        "api_key_env": "OPENAI_API_KEY",
        "base_url_env": "OPENAI_BASE_URL",
        "default_base_url": "https://" + "api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "input_usd_per_1m": 0.15,
        "output_usd_per_1m": 0.60,
    },
    "deepseek": {
        "api_key_env": "DEEPSEEK_API_KEY",
        "base_url_env": "DEEPSEEK_BASE_URL",
        "default_base_url": "https://" + "api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "input_usd_per_1m": 0.27,
        "output_usd_per_1m": 1.10,
    },
    "ollama": {
        "api_key_env": "OLLAMA_API_KEY",
        "base_url_env": "OLLAMA_BASE_URL",
        "default_base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen2.5:7b",
        "input_usd_per_1m": 0.0,
        "output_usd_per_1m": 0.0,
    },
    "local_http": {
        "api_key_env": "LOCAL_LLM_API_KEY",
        "base_url_env": "LOCAL_LLM_BASE_URL",
        "default_base_url": "http://127.0.0.1:8000/v1",
        "default_model": "local-model",
        "input_usd_per_1m": 0.0,
        "output_usd_per_1m": 0.0,
    },
}


class BudgetTracker:
    """Hard per-run call, token, and USD cost guard preventing runaway autonomous loops."""

    def __init__(
        self,
        *,
        max_calls: int = 40,
        max_tokens: int = 200_000,
        max_cost_usd: float = 1.0,
    ) -> None:
        self.max_calls = int(max_calls)
        self.max_tokens = int(max_tokens)
        self.max_cost_usd = float(max_cost_usd)
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.cost_usd = 0.0

    def check_available(self) -> str | None:
        if self.calls >= self.max_calls:
            return f"max_calls budget reached ({self.calls}/{self.max_calls})"
        if (self.prompt_tokens + self.completion_tokens) >= self.max_tokens:
            return f"max_tokens budget reached ({self.prompt_tokens + self.completion_tokens}/{self.max_tokens})"
        if self.cost_usd >= self.max_cost_usd:
            return f"max_cost_usd budget reached (${self.cost_usd:.4f}/${self.max_cost_usd:.4f})"
        return None

    def record(self, usage: dict[str, Any] | None, *, provider: str = "openai") -> float:
        self.calls += 1
        if not isinstance(usage, dict):
            return 0.0
        pt = int(usage.get("prompt_tokens") or 0)
        ct = int(usage.get("completion_tokens") or 0)
        self.prompt_tokens += pt
        self.completion_tokens += ct
        if isinstance(usage.get("cost_usd"), (int, float)):
            call_cost = float(usage["cost_usd"])
        else:
            rates = PROVIDER_DEFAULTS.get(provider, PROVIDER_DEFAULTS["openai"])
            call_cost = (pt / 1_000_000.0) * rates["input_usd_per_1m"] + (ct / 1_000_000.0) * rates["output_usd_per_1m"]
        self.cost_usd += call_cost
        return round(call_cost, 6)

    def snapshot(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "max_calls": self.max_calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.prompt_tokens + self.completion_tokens,
            "max_tokens": self.max_tokens,
            "estimated_cost_usd": round(self.cost_usd, 6),
            "max_cost_usd": self.max_cost_usd,
        }


def _extract_json_or_text(content: str) -> Any:
    text = (content or "").strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    fenced = re.search(r"```(?:json)?\s*\n([\s\S]*?)```", text, re.IGNORECASE)
    if fenced:
        try:
            return json.loads(fenced.group(1).strip())
        except Exception:
            pass
    return content


def _is_loopback_url(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return host in {"127.0.0.1", "localhost", "::1"}


def build_provider_config(
    provider: str,
    *,
    model: str | None = None,
    allow_network: bool = False,
    base_url: str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 4096,
    timeout_seconds: int = 120,
) -> ModelConfig:
    """Create a standardized ModelConfig for OpenAI, DeepSeek, Ollama, or local HTTP endpoints."""
    key = provider.lower().strip()
    meta = PROVIDER_DEFAULTS.get(key, PROVIDER_DEFAULTS["openai"])
    extra: dict[str, Any] = {}
    if base_url:
        extra["base_url_override"] = base_url.rstrip("/")
    return ModelConfig(
        provider=key,
        model=model or meta["default_model"],
        temperature=temperature,
        max_tokens=max_tokens,
        timeout_seconds=timeout_seconds,
        allow_network=allow_network,
        base_url_env=meta["base_url_env"],
        api_key_env=meta["api_key_env"],
        extra=extra,
    )


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_json(obj: Any) -> str:
    payload = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return _sha256_text(payload)


@dataclass(frozen=True)
class ModelConfig:
    """Versioned model + optional adapter configuration for one research environment."""

    provider: str = "local_callable"
    model: str = "frozen-base-v1"
    version: str = "1.0"
    adapter_id: str | None = None
    adapter_path: str | None = None
    temperature: float = 0.0
    max_tokens: int = 4096
    timeout_seconds: int = 120
    allow_network: bool = False
    base_url_env: str = "OPENAI_BASE_URL"
    api_key_env: str = "OPENAI_API_KEY"
    extra: dict[str, Any] = field(default_factory=dict)

    def adapter_sha256(self) -> str | None:
        if not self.adapter_path:
            return None
        p = Path(self.adapter_path)
        if p.is_file():
            return core.digest(p)
        if p.is_dir():
            h = hashlib.sha256()
            for child in sorted(f for f in p.rglob("*") if f.is_file()):
                h.update(child.relative_to(p).as_posix().encode("utf-8"))
                h.update(child.read_bytes())
            return h.hexdigest()
        return None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["adapter_sha256"] = self.adapter_sha256()
        return data


@dataclass(frozen=True)
class ModelRequest:
    """Context-isolated request passed into a ModelRunner (zero implicit chat history)."""

    env_id: str
    role: str
    system_prompt: str
    user_payload: dict[str, Any]
    allowed_tools: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ModelRunRecord:
    """Complete auditable execution record for one model invocation."""

    env_id: str
    role: str
    provider: str
    model: str
    model_version: str
    adapter_id: str | None
    adapter_sha256: str | None
    input_sha256: str
    prompt_sha256: str
    code_sha256: str
    exit_status: str  # "ok" | "timeout" | "error" | "network_blocked"
    elapsed_seconds: float
    output: Any
    raw_text: str | None = None
    usage: dict[str, Any] | None = None
    error: str | None = None
    recorded_at: str = field(default_factory=core.now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ModelRunner(Protocol):
    config: ModelConfig

    def invoke(self, request: ModelRequest) -> ModelRunRecord: ...


class CallableRunner:
    """Deterministic Python callable runner for offline testing, regression, and custom adapters."""

    def __init__(self, config: ModelConfig, handler: Callable[[ModelRequest, ModelConfig], Any]) -> None:
        self.config = config
        self._handler = handler

    def invoke(self, request: ModelRequest) -> ModelRunRecord:
        started = time.monotonic()
        in_hash = _sha256_json(request.user_payload)
        pr_hash = _sha256_text(request.system_prompt)
        code_hash = core.code_fingerprint()
        try:
            out = self._handler(request, self.config)
            raw_text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
            return ModelRunRecord(
                env_id=request.env_id,
                role=request.role,
                provider=self.config.provider,
                model=self.config.model,
                model_version=self.config.version,
                adapter_id=self.config.adapter_id,
                adapter_sha256=self.config.adapter_sha256(),
                input_sha256=in_hash,
                prompt_sha256=pr_hash,
                code_sha256=code_hash,
                exit_status="ok",
                elapsed_seconds=round(time.monotonic() - started, 4),
                output=out,
                raw_text=raw_text,
                usage={"prompt_tokens": None, "completion_tokens": None, "cost_usd": 0.0},
                error=None,
            )
        except Exception as exc:
            return ModelRunRecord(
                env_id=request.env_id,
                role=request.role,
                provider=self.config.provider,
                model=self.config.model,
                model_version=self.config.version,
                adapter_id=self.config.adapter_id,
                adapter_sha256=self.config.adapter_sha256(),
                input_sha256=in_hash,
                prompt_sha256=pr_hash,
                code_sha256=code_hash,
                exit_status="error",
                elapsed_seconds=round(time.monotonic() - started, 4),
                output=None,
                raw_text=None,
                usage=None,
                error=str(exc),
            )


class SubprocessRunner:
    """Invoke any local inference command/script (including local LoRA adapter scripts) cleanly."""

    def __init__(self, config: ModelConfig, command: list[str]) -> None:
        self.config = config
        self._command = list(command)

    def invoke(self, request: ModelRequest) -> ModelRunRecord:
        started = time.monotonic()
        in_hash = _sha256_json(request.user_payload)
        pr_hash = _sha256_text(request.system_prompt)
        code_hash = core.code_fingerprint()
        with tempfile.TemporaryDirectory(prefix="epistat-model-") as tmp:
            req_path = Path(tmp) / "request.json"
            out_path = Path(tmp) / "response.json"
            core.json_write(req_path, {
                "env_id": request.env_id,
                "role": request.role,
                "system_prompt": request.system_prompt,
                "user_payload": request.user_payload,
                "allowed_tools": list(request.allowed_tools),
                "model_config": self.config.to_dict(),
            })
            cmd = [*self._command, "--input", str(req_path), "--output", str(out_path)]
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=core.ROOT,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.config.timeout_seconds,
                )
            except subprocess.TimeoutExpired:
                return ModelRunRecord(
                    env_id=request.env_id, role=request.role, provider=self.config.provider,
                    model=self.config.model, model_version=self.config.version,
                    adapter_id=self.config.adapter_id, adapter_sha256=self.config.adapter_sha256(),
                    input_sha256=in_hash, prompt_sha256=pr_hash, code_sha256=code_hash,
                    exit_status="timeout", elapsed_seconds=round(time.monotonic() - started, 4),
                    output=None, error=f"Subprocess timed out after {self.config.timeout_seconds}s",
                )
            elapsed = round(time.monotonic() - started, 4)
            if proc.returncode != 0 or not out_path.is_file():
                return ModelRunRecord(
                    env_id=request.env_id, role=request.role, provider=self.config.provider,
                    model=self.config.model, model_version=self.config.version,
                    adapter_id=self.config.adapter_id, adapter_sha256=self.config.adapter_sha256(),
                    input_sha256=in_hash, prompt_sha256=pr_hash, code_sha256=code_hash,
                    exit_status="error", elapsed_seconds=elapsed, output=None,
                    error=(proc.stderr or proc.stdout or f"exit_code={proc.returncode}").strip()[:800],
                )
            try:
                data = core.json_read(out_path)
            except Exception as exc:
                return ModelRunRecord(
                    env_id=request.env_id, role=request.role, provider=self.config.provider,
                    model=self.config.model, model_version=self.config.version,
                    adapter_id=self.config.adapter_id, adapter_sha256=self.config.adapter_sha256(),
                    input_sha256=in_hash, prompt_sha256=pr_hash, code_sha256=code_hash,
                    exit_status="error", elapsed_seconds=elapsed, output=None,
                    error=f"Invalid JSON from model subprocess: {exc}",
                )
            output = data.get("output", data) if isinstance(data, dict) else data
            usage = data.get("usage") if isinstance(data, dict) else None
            return ModelRunRecord(
                env_id=request.env_id, role=request.role, provider=self.config.provider,
                model=self.config.model, model_version=self.config.version,
                adapter_id=self.config.adapter_id, adapter_sha256=self.config.adapter_sha256(),
                input_sha256=in_hash, prompt_sha256=pr_hash, code_sha256=code_hash,
                exit_status="ok", elapsed_seconds=elapsed, output=output,
                raw_text=json.dumps(output, ensure_ascii=False), usage=usage, error=None,
            )


class OpenAICompatibleRunner:
    """Opt-in standard-library HTTP runner for OpenAI-compatible inference endpoints
    (OpenAI, DeepSeek, Ollama, vLLM, and local mock servers).

    Enforces:
    - `allow_network=False` by default (loopback endpoints still require allow_network=True).
    - Public-data-only egress check on non-loopback hosts (`data_visibility != 'private'`).
    - Hard `BudgetTracker` enforcement (calls, tokens, USD cost).
    - Multimodal `image_data_uri` forwarding for VLM Visual QA.
    - Clean retry on transient HTTP 429/5xx errors and JSON fence extraction.
    """

    def __init__(
        self,
        config: ModelConfig,
        *,
        budget: BudgetTracker | None = None,
        max_retries: int = 2,
    ) -> None:
        self.config = config
        self.budget = budget
        self.max_retries = max(0, int(max_retries))

    def _resolve_base_url(self) -> str:
        override = (self.config.extra or {}).get("base_url_override")
        if isinstance(override, str) and override.strip():
            return override.strip().rstrip("/")
        meta = PROVIDER_DEFAULTS.get(self.config.provider, PROVIDER_DEFAULTS["openai"])
        return os.environ.get(self.config.base_url_env, meta["default_base_url"]).rstrip("/")

    def _make_error_record(
        self,
        request: ModelRequest,
        in_hash: str,
        pr_hash: str,
        code_hash: str,
        status: str,
        message: str,
        elapsed: float = 0.0,
    ) -> ModelRunRecord:
        return ModelRunRecord(
            env_id=request.env_id,
            role=request.role,
            provider=self.config.provider,
            model=self.config.model,
            model_version=self.config.version,
            adapter_id=self.config.adapter_id,
            adapter_sha256=self.config.adapter_sha256(),
            input_sha256=in_hash,
            prompt_sha256=pr_hash,
            code_sha256=code_hash,
            exit_status=status,
            elapsed_seconds=round(elapsed, 4),
            output=None,
            error=message,
        )

    def invoke(self, request: ModelRequest) -> ModelRunRecord:
        started = time.monotonic()
        in_hash = _sha256_json(request.user_payload)
        pr_hash = _sha256_text(request.system_prompt)
        code_hash = core.code_fingerprint()

        if not self.config.allow_network:
            return self._make_error_record(
                request, in_hash, pr_hash, code_hash, "network_blocked",
                "External network inference disabled by default (allow_network=False).",
            )

        base_url = self._resolve_base_url()
        is_local = _is_loopback_url(base_url)

        # Public-data-only egress guard on non-loopback endpoints
        visibility = str(request.metadata.get("data_visibility", "public")).lower()
        if not is_local and visibility != "public":
            return self._make_error_record(
                request, in_hash, pr_hash, code_hash, "private_egress_blocked",
                f"Refusing to transmit non-public payload (data_visibility={visibility!r}) to external endpoint.",
            )

        if self.budget is not None:
            over = self.budget.check_available()
            if over:
                return self._make_error_record(
                    request, in_hash, pr_hash, code_hash, "budget_exhausted", over,
                )

        api_key = os.environ.get(self.config.api_key_env, "").strip()
        if not api_key and not is_local:
            return self._make_error_record(
                request, in_hash, pr_hash, code_hash, "error",
                f"Missing API key environment variable: {self.config.api_key_env}",
            )

        # Support multimodal image_data_uri cleanly for VLM visual review
        payload_copy = dict(request.user_payload)
        img_uri = payload_copy.pop("image_data_uri", None)
        if isinstance(img_uri, str) and img_uri.startswith("data:image/"):
            user_content: Any = [
                {"type": "text", "text": json.dumps(payload_copy, ensure_ascii=False)},
                {"type": "image_url", "image_url": {"url": img_uri}},
            ]
        else:
            user_content = json.dumps(request.user_payload, ensure_ascii=False)

        body = json.dumps({
            "model": self.config.model,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": user_content},
            ],
        }).encode("utf-8")

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        last_err: str = ""
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(f"{base_url}/chat/completions", data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.config.timeout_seconds) as resp:  # epistat-guard: allow(NET001): opt-in allow_network=True runner with public-egress and budget guards
                    parsed = json.loads(resp.read().decode("utf-8"))
                content = parsed["choices"][0]["message"]["content"]
                output = _extract_json_or_text(content)
                usage = dict(parsed.get("usage") or {})
                if self.budget is not None:
                    call_cost = self.budget.record(usage, provider=self.config.provider)
                    usage["cost_usd"] = call_cost
                return ModelRunRecord(
                    env_id=request.env_id,
                    role=request.role,
                    provider=self.config.provider,
                    model=parsed.get("model", self.config.model),
                    model_version=self.config.version,
                    adapter_id=self.config.adapter_id,
                    adapter_sha256=self.config.adapter_sha256(),
                    input_sha256=in_hash,
                    prompt_sha256=pr_hash,
                    code_sha256=code_hash,
                    exit_status="ok",
                    elapsed_seconds=round(time.monotonic() - started, 4),
                    output=output,
                    raw_text=content,
                    usage=usage,
                    error=None,
                )
            except urllib.error.HTTPError as exc:
                last_err = f"HTTP {exc.code}: {exc.reason}"
                if exc.code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                    time.sleep(0.25 * (attempt + 1))
                    continue
                break
            except Exception as exc:
                last_err = str(exc)
                break

        return self._make_error_record(
            request, in_hash, pr_hash, code_hash, "error", last_err,
            elapsed=time.monotonic() - started,
        )


def describe_cross_model_pairing(author_runner: ModelRunner, reviewer_runner: ModelRunner) -> dict[str, Any]:
    """Audit whether Author and Blind Reviewer use distinct models/providers (ARIS adversarial pattern)."""
    a, r = author_runner.config, reviewer_runner.config
    distinct = (a.provider != r.provider) or (a.model != r.model)
    return {
        "author": {"provider": a.provider, "model": a.model, "version": a.version},
        "reviewer": {"provider": r.provider, "model": r.model, "version": r.version},
        "cross_model_adversarial": distinct,
        "isolation_mode": "cross_model_adversarial" if distinct else "same_model_isolated_context",
    }
