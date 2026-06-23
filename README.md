# GLM-OCR Paper OCR MCP

Python MCP server that wraps the official GLM-OCR SDK so agents can parse paper PDFs or document images into Markdown.

## Portable Windows App

The repository also contains an independent drag-and-drop Windows entry point. It calls the GLM-OCR MaaS API directly and does not require an MCP client.

Build it from the project root:

```powershell
powershell -ExecutionPolicy Bypass -File .\build_portable.ps1
```

The script runs tests and creates `dist\GLM-OCR便携版.zip`. End-user instructions are maintained in `说明书.md`; `config.ini` must remain beside the EXE.

## Features

- `parse_paper_pdf`: parse a local PDF/image file or remote URL with GLM-OCR.
- Backends:
  - `maas`: hosted Z.ai / BigModel API, requires `ZHIPU_API_KEY`.
  - `sdk_server`: self-hosted GLM-OCR SDK Server, requires `GLM_OCR_API_URL`.
  - `self_hosted`: vLLM/SGLang GLM-OCR service, requires `GLM_OCR_API_HOST`.
- Optional `output_dir` writes `paper.md` and, when requested, `layout.json`.
- Supported local file types: `.pdf`, `.png`, `.jpg`, `.jpeg`, `.webp`.

## Install

```powershell
cd D:\repository\tools\glm-ocr-mcp
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .[dev]
```

For local layout detection plus vLLM/SGLang self-hosting support:

```powershell
.\.venv\Scripts\python.exe -m pip install -e .[selfhosted]
```

## Configure

Copy `.env.example` values into your MCP host environment.

### MaaS API

```powershell
$env:ZHIPU_API_KEY="your-zhipu-api-key"
```

### SDK Server

```powershell
$env:GLM_OCR_API_URL="http://localhost:5002/glmocr/parse"
```

### vLLM / SGLang

```powershell
$env:GLM_OCR_API_HOST="localhost"
$env:GLM_OCR_API_PORT="8080"
```

## Run

```powershell
.\.venv\Scripts\python.exe -m glm_ocr_mcp.server
```

Or via console script after install:

```powershell
.\.venv\Scripts\glm-ocr-mcp.exe
```

## MCP Client Config Example

```json
{
  "mcpServers": {
    "glm-ocr": {
      "command": "D:\\repository\\tools\\glm-ocr-mcp\\.venv\\Scripts\\python.exe",
      "args": ["-m", "glm_ocr_mcp.server"],
      "env": {
        "ZHIPU_API_KEY": "your-zhipu-api-key"
      }
    }
  }
}
```

## Tool Input

```json
{
  "source": "D:\\papers\\example.pdf",
  "source_type": "file",
  "backend": "maas",
  "output_dir": "D:\\papers\\example_ocr",
  "include_layout": true
}
```

## Tool Output

```json
{
  "success": true,
  "markdown": "# Parsed paper content...",
  "source": "D:\\papers\\example.pdf",
  "backend": "maas",
  "output_files": {
    "markdown": "D:\\papers\\example_ocr\\paper.md",
    "layout": "D:\\papers\\example_ocr\\layout.json"
  },
  "layout_details": [],
  "metadata": {
    "timestamp": "2026-06-17T00:00:00Z",
    "server": "glm-ocr-mcp",
    "duration_ms": 1000
  }
}
```

Errors are returned as structured objects with `success: false` and an `error.code`, such as `MISSING_API_KEY`, `FILE_NOT_FOUND`, `RATE_LIMITED`, or `BACKEND_UNREACHABLE`.

If a tool call fails, read the MCP resource `glm-ocr-mcp://troubleshooting` or `docs/troubleshooting.md` for API key setup, MaaS usage, and self-hosted deployment notes. Error responses include both references in the `troubleshooting` field.

## Validate

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m glm_ocr_mcp.server
```

Use MCP Inspector from another shell if you want manual tool calls.
