import json
from pathlib import Path

import pytest

from glm_ocr_mcp import server


def test_missing_api_key_returns_structured_error(monkeypatch):
    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)

    result = server.parse_paper_pdf("paper.pdf")

    assert result["success"] is False
    assert result["error"]["code"] == "MISSING_API_KEY"
    assert result["troubleshooting"]["resource_uri"] == server.TROUBLESHOOTING_RESOURCE_URI
    assert result["troubleshooting"]["doc_path"].endswith("docs\\troubleshooting.md")


def test_invalid_source_type_returns_validation_error(monkeypatch):
    monkeypatch.setenv("ZHIPU_API_KEY", "test-key")

    result = server.parse_paper_pdf("paper.pdf", source_type="invalid")

    assert result["success"] is False
    assert result["error"]["code"] == "VALIDATION_ERROR"


def test_missing_file_returns_structured_error(monkeypatch, tmp_path):
    monkeypatch.setenv("ZHIPU_API_KEY", "test-key")

    result = server.parse_paper_pdf(str(tmp_path / "missing.pdf"))

    assert result["success"] is False
    assert result["error"]["code"] == "FILE_NOT_FOUND"


def test_unsupported_file_type_returns_structured_error(monkeypatch, tmp_path):
    monkeypatch.setenv("ZHIPU_API_KEY", "test-key")
    text_file = tmp_path / "paper.txt"
    text_file.write_text("not a pdf", encoding="utf-8")

    result = server.parse_paper_pdf(str(text_file))

    assert result["success"] is False
    assert result["error"]["code"] == "UNSUPPORTED_FILE_TYPE"


def test_parse_success_saves_markdown_and_layout(monkeypatch, tmp_path):
    monkeypatch.setenv("ZHIPU_API_KEY", "test-key")
    paper = tmp_path / "paper.pdf"
    paper.write_bytes(b"%PDF-1.7\n")
    output_dir = tmp_path / "ocr"

    def fake_call_glmocr(source, backend):
        assert source == str(paper.resolve())
        assert backend is server.Backend.maas
        return {"text": "# Parsed Paper\n", "layout_details": [{"page": 1}]}

    monkeypatch.setattr(server, "_call_glmocr", fake_call_glmocr)

    result = server.parse_paper_pdf(
        str(paper),
        output_dir=str(output_dir),
        include_layout=True,
    )

    assert result["success"] is True
    assert result["markdown"] == "# Parsed Paper\n"
    assert Path(result["output_files"]["markdown"]).read_text(encoding="utf-8") == "# Parsed Paper\n"
    assert json.loads(Path(result["output_files"]["layout"]).read_text(encoding="utf-8")) == [{"page": 1}]
    assert result["layout_details"] == [{"page": 1}]


def test_extracts_official_pipeline_result_shape():
    class FakePipelineResult:
        markdown_result = "# Official Shape\n"
        json_result = [{"type": "title"}]

    markdown, layout = server._extract_result_payload(FakePipelineResult())

    assert markdown == "# Official Shape\n"
    assert layout == [{"type": "title"}]


def test_sdk_server_requires_api_url(monkeypatch, tmp_path):
    monkeypatch.delenv("GLM_OCR_API_URL", raising=False)
    paper = tmp_path / "paper.pdf"
    paper.write_bytes(b"%PDF-1.7\n")

    result = server.parse_paper_pdf(str(paper), backend="sdk_server")

    assert result["success"] is False
    assert result["error"]["code"] == "MISSING_BACKEND_CONFIG"


def test_url_source_with_sdk_server(monkeypatch):
    monkeypatch.setenv("GLM_OCR_API_URL", "http://localhost:5002/glmocr/parse")

    def fake_call_glmocr(source, backend):
        assert source == "https://example.com/paper.pdf"
        assert backend is server.Backend.sdk_server
        return {"text": "url markdown"}

    monkeypatch.setattr(server, "_call_glmocr", fake_call_glmocr)

    result = server.parse_paper_pdf(
        "https://example.com/paper.pdf",
        source_type="url",
        backend="sdk_server",
    )

    assert result["success"] is True
    assert result["markdown"] == "url markdown"


@pytest.mark.parametrize("message,expected", [
    ("401 unauthorized", "AUTHENTICATION_FAILED"),
    ("429 rate limit", "RATE_LIMITED"),
    ("request timeout", "OCR_TIMEOUT"),
    ("connection refused", "BACKEND_UNREACHABLE"),
    ("bad output", "OCR_FAILED"),
])
def test_classify_sdk_error(message, expected):
    assert server._classify_sdk_error(Exception(message)) == expected


def test_troubleshooting_docs_resource_reads_markdown():
    text = server.troubleshooting_docs()

    assert "GLM-OCR MCP Troubleshooting" in text
    assert "ZHIPU_API_KEY" in text
    assert "Self-hosted Setup" in text
