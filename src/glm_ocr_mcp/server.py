from __future__ import annotations

import json
import os
import time
from enum import Enum
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from mcp.server.fastmcp import FastMCP
from dotenv import load_dotenv
from pydantic import BaseModel, Field, ValidationError, field_validator

SUPPORTED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
DEFAULT_MAX_FILE_SIZE_MB = 200
DEFAULT_TIMEOUT_SECONDS = 600
PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE_PATH = PROJECT_ROOT / ".env"
TROUBLESHOOTING_DOC_PATH = Path(__file__).resolve().parents[2] / "docs" / "troubleshooting.md"
TROUBLESHOOTING_RESOURCE_URI = "glm-ocr-mcp://troubleshooting"

load_dotenv(ENV_FILE_PATH, override=False)


class SourceType(str, Enum):
    file = "file"
    url = "url"


class Backend(str, Enum):
    maas = "maas"
    sdk_server = "sdk_server"
    self_hosted = "self_hosted"


class PaperParseRequest(BaseModel):
    source: str = Field(..., min_length=1)
    source_type: SourceType = SourceType.file
    backend: Backend = Backend.maas
    output_dir: str | None = None
    include_layout: bool = False
    max_file_size_mb: int = Field(DEFAULT_MAX_FILE_SIZE_MB, ge=1, le=2048)

    @field_validator("source")
    @classmethod
    def validate_source(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("source must not be empty")
        return stripped


class OcrToolError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


mcp = FastMCP("glm-ocr-mcp")


@mcp.resource(TROUBLESHOOTING_RESOURCE_URI)
def troubleshooting_docs() -> str:
    """Troubleshooting guide for GLM-OCR MCP setup and backend failures."""
    return TROUBLESHOOTING_DOC_PATH.read_text(encoding="utf-8")


def _error_response(error: Exception, *, source: str | None = None, backend: str | None = None) -> dict[str, Any]:
    troubleshooting = _troubleshooting_reference()
    if isinstance(error, ValidationError):
        return {
            "success": False,
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "Invalid input parameters",
                "details": json.loads(error.json()),
            },
            "troubleshooting": troubleshooting,
            "source": source,
            "backend": backend,
            "output_files": {},
            "metadata": _metadata(),
        }

    if isinstance(error, OcrToolError):
        return {
            "success": False,
            "error": {
                "code": error.code,
                "message": error.message,
                "details": error.details,
            },
            "troubleshooting": troubleshooting,
            "source": source,
            "backend": backend,
            "output_files": {},
            "metadata": _metadata(),
        }

    return {
        "success": False,
        "error": {
            "code": _classify_sdk_error(error),
            "message": str(error) or "Unknown GLM-OCR error",
            "details": {},
        },
        "troubleshooting": troubleshooting,
        "source": source,
        "backend": backend,
        "output_files": {},
        "metadata": _metadata(),
    }


def _metadata(started_at: float | None = None) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "server": "glm-ocr-mcp",
    }
    if started_at is not None:
        metadata["duration_ms"] = round((time.perf_counter() - started_at) * 1000)
    return metadata


def _troubleshooting_reference() -> dict[str, str]:
    return {
        "message": "If this MCP call failed, read the troubleshooting documentation for API key and self-hosted setup.",
        "resource_uri": TROUBLESHOOTING_RESOURCE_URI,
        "doc_path": str(TROUBLESHOOTING_DOC_PATH),
    }


def _classify_sdk_error(error: Exception) -> str:
    message = str(error).lower()
    if "401" in message or "403" in message or "unauthorized" in message or "forbidden" in message:
        return "AUTHENTICATION_FAILED"
    if "429" in message or "rate limit" in message or "quota" in message:
        return "RATE_LIMITED"
    if "timeout" in message or "timed out" in message:
        return "OCR_TIMEOUT"
    if "connection" in message or "connect" in message or "refused" in message:
        return "BACKEND_UNREACHABLE"
    return "OCR_FAILED"


def _validate_local_file(request: PaperParseRequest) -> Path:
    path = Path(request.source).expanduser().resolve()
    if not path.exists():
        raise OcrToolError("FILE_NOT_FOUND", f"Local file does not exist: {path}")
    if not path.is_file():
        raise OcrToolError("INVALID_FILE", f"Source is not a file: {path}")
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise OcrToolError(
            "UNSUPPORTED_FILE_TYPE",
            f"Unsupported file extension '{path.suffix}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}",
        )

    max_bytes = request.max_file_size_mb * 1024 * 1024
    size = path.stat().st_size
    if size > max_bytes:
        raise OcrToolError(
            "FILE_TOO_LARGE",
            f"File is {round(size / 1024 / 1024, 2)} MB, above max_file_size_mb={request.max_file_size_mb}",
        )
    return path


def _validate_url(source: str) -> str:
    parsed = urlparse(source)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise OcrToolError("INVALID_URL", "source_type=url requires an http(s) URL")

    suffix = Path(parsed.path).suffix.lower()
    if suffix and suffix not in SUPPORTED_EXTENSIONS:
        raise OcrToolError(
            "UNSUPPORTED_FILE_TYPE",
            f"Unsupported URL extension '{suffix}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}",
        )
    return source


def _require_backend_env(backend: Backend) -> None:
    if backend is Backend.maas and not os.getenv("ZHIPU_API_KEY"):
        raise OcrToolError(
            "MISSING_API_KEY",
            "ZHIPU_API_KEY is required for backend=maas. Get a key from https://open.bigmodel.cn",
        )
    if backend is Backend.sdk_server and not os.getenv("GLM_OCR_API_URL"):
        raise OcrToolError(
            "MISSING_BACKEND_CONFIG",
            "GLM_OCR_API_URL is required for backend=sdk_server, for example http://localhost:5002/glmocr/parse",
        )
    if backend is Backend.self_hosted and not os.getenv("GLM_OCR_API_HOST"):
        raise OcrToolError(
            "MISSING_BACKEND_CONFIG",
            "GLM_OCR_API_HOST is required for backend=self_hosted",
        )


def _timeout_seconds() -> int:
    raw_timeout = os.getenv("GLM_OCR_TIMEOUT")
    if not raw_timeout:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        return int(raw_timeout)
    except ValueError as error:
        raise OcrToolError("INVALID_TIMEOUT", "GLM_OCR_TIMEOUT must be an integer number of seconds") from error


def _ocr_api_port() -> int:
    raw_port = os.getenv("GLM_OCR_API_PORT", "8080")
    try:
        return int(raw_port)
    except ValueError as error:
        raise OcrToolError("INVALID_BACKEND_CONFIG", "GLM_OCR_API_PORT must be an integer") from error


def _extract_result_payload(result: Any) -> tuple[str, Any]:
    markdown = _first_present(result, ["markdown_result", "markdown", "text", "md", "content"])
    layout = _first_present(result, ["layout_details", "layout", "json_result", "raw_json_result", "result"])

    if not markdown and hasattr(result, "json_result"):
        json_result = getattr(result, "json_result")
        markdown = _first_present(json_result, ["markdown", "text", "md", "content"])
        layout = layout or json_result

    if not markdown and isinstance(result, str):
        markdown = result

    if markdown is None:
        markdown = ""
    if not isinstance(markdown, str):
        markdown = json.dumps(markdown, ensure_ascii=False, indent=2)

    return markdown, layout


def _first_present(container: Any, names: list[str]) -> Any:
    for name in names:
        if isinstance(container, dict) and name in container and container[name] is not None:
            return container[name]
        if hasattr(container, name):
            value = getattr(container, name)
            if value is not None:
                return value
    return None


def _save_outputs(
    output_dir: str | None,
    markdown: str,
    layout_details: Any,
    include_layout: bool,
) -> dict[str, str]:
    if not output_dir:
        return {}

    directory = Path(output_dir).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)

    markdown_path = directory / "paper.md"
    markdown_path.write_text(markdown, encoding="utf-8")

    outputs = {"markdown": str(markdown_path)}

    if include_layout and layout_details is not None:
        layout_path = directory / "layout.json"
        layout_path.write_text(json.dumps(layout_details, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        outputs["layout"] = str(layout_path)

    return outputs


def _call_glmocr(source: str, backend: Backend) -> Any:
    try:
        from glmocr import GlmOcr, parse
    except ImportError as error:
        raise OcrToolError(
            "DEPENDENCY_MISSING",
            "glmocr is not installed. Install this project with `pip install -e .`.",
        ) from error

    timeout = _timeout_seconds()

    if backend is Backend.maas:
        return parse(
            source,
            api_key=os.environ["ZHIPU_API_KEY"],
            api_url=os.getenv("GLM_OCR_API_URL"),
            mode="maas",
            timeout=timeout,
            save_layout_visualization=False,
        )

    if backend is Backend.sdk_server:
        return parse(
            source,
            api_key=os.getenv("ZHIPU_API_KEY", "self-hosted"),
            api_url=os.environ["GLM_OCR_API_URL"],
            mode="maas",
            timeout=timeout,
            save_layout_visualization=False,
        )

    with GlmOcr(
        mode="selfhosted",
        timeout=timeout,
        ocr_api_host=os.environ["GLM_OCR_API_HOST"],
        ocr_api_port=_ocr_api_port(),
    ) as parser:
        return parser.parse(source, save_layout_visualization=False)


def parse_paper_pdf_impl(
    source: str,
    source_type: str = "file",
    backend: str = "maas",
    output_dir: str | None = None,
    include_layout: bool = False,
    max_file_size_mb: int = DEFAULT_MAX_FILE_SIZE_MB,
) -> dict[str, Any]:
    started_at = time.perf_counter()
    request = PaperParseRequest(
        source=source,
        source_type=source_type,
        backend=backend,
        output_dir=output_dir,
        include_layout=include_layout,
        max_file_size_mb=max_file_size_mb,
    )

    _require_backend_env(request.backend)

    if request.source_type is SourceType.file:
        parsed_source = str(_validate_local_file(request))
    else:
        parsed_source = _validate_url(request.source)

    result = _call_glmocr(parsed_source, request.backend)
    markdown, layout_details = _extract_result_payload(result)
    output_files = _save_outputs(request.output_dir, markdown, layout_details, request.include_layout)

    response: dict[str, Any] = {
        "success": True,
        "markdown": markdown,
        "source": parsed_source,
        "backend": request.backend.value,
        "output_files": output_files,
        "metadata": _metadata(started_at),
    }
    if request.include_layout:
        response["layout_details"] = layout_details
    return response


@mcp.tool()
def parse_paper_pdf(
    source: str,
    source_type: str = "file",
    backend: str = "maas",
    output_dir: str | None = None,
    include_layout: bool = False,
    max_file_size_mb: int = DEFAULT_MAX_FILE_SIZE_MB,
) -> dict[str, Any]:
    """Parse a paper PDF or document image to Markdown using GLM-OCR.

    Args:
        source: Local file path or remote http(s) URL.
        source_type: "file" for local paths or "url" for remote URLs.
        backend: "maas", "sdk_server", or "self_hosted".
        output_dir: Optional directory for paper.md and layout.json.
        include_layout: Include GLM-OCR layout details in response and output files.
        max_file_size_mb: Maximum local file size accepted by this MCP tool.
    """
    try:
        return parse_paper_pdf_impl(
            source=source,
            source_type=source_type,
            backend=backend,
            output_dir=output_dir,
            include_layout=include_layout,
            max_file_size_mb=max_file_size_mb,
        )
    except Exception as error:
        return _error_response(error, source=source, backend=backend)


@mcp.tool()
def health_check() -> dict[str, Any]:
    """Check GLM-OCR MCP server health and dependency availability."""
    try:
        import glmocr  # noqa: F401

        glmocr_available = True
    except ImportError:
        glmocr_available = False

    return {
        "success": True,
        "status": "healthy",
        "glmocr_available": glmocr_available,
        "supported_extensions": sorted(SUPPORTED_EXTENSIONS),
        "configured_backends": {
            "maas": bool(os.getenv("ZHIPU_API_KEY")),
            "sdk_server": bool(os.getenv("GLM_OCR_API_URL")),
            "self_hosted": bool(os.getenv("GLM_OCR_API_HOST")),
        },
        "metadata": _metadata(),
    }


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
