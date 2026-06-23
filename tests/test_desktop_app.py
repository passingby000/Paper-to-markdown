import json
from pathlib import Path

import pytest
from PIL import Image

from glm_ocr_desktop import app


@pytest.fixture
def config():
    return app.AppConfig("secret.test", max_file_size_mb=1)


def test_load_config_reads_utf8_ini(tmp_path):
    config_path = tmp_path / "config.ini"
    config_path.write_text(
        "[GLM_OCR]\n"
        "api_key = 测试.key\n"
        "api_url = https://example.com/ocr\n"
        "timeout_seconds = 30\n"
        "max_file_size_mb = 12\n",
        encoding="utf-8",
    )

    result = app.load_config(config_path)

    assert result.api_key == "测试.key"
    assert result.api_url == "https://example.com/ocr"
    assert result.timeout_seconds == 30
    assert result.max_file_size_mb == 12


def test_load_config_rejects_missing_key(tmp_path):
    config_path = tmp_path / "config.ini"
    config_path.write_text("[GLM_OCR]\napi_key =\n", encoding="utf-8")

    with pytest.raises(app.DesktopAppError, match="api_key 为空"):
        app.load_config(config_path)


def test_split_dragged_paths_handles_spaces_and_chinese():
    result = app.split_dragged_paths('"C:\\资料 文件\\论文一.pdf" "D:\\图片\\图 2.png"')

    assert result == ["C:\\资料 文件\\论文一.pdf", "D:\\图片\\图 2.png"]


def test_validate_source_accepts_supported_file(tmp_path, config):
    import pymupdf

    source = tmp_path / "中文 文档.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(source)
    document.close()

    assert app.validate_source(str(source), config) == source.resolve()


def test_validate_source_rejects_unsupported_file(tmp_path, config):
    source = tmp_path / "文档.txt"
    source.write_text("text", encoding="utf-8")

    with pytest.raises(app.DesktopAppError, match="不支持"):
        app.validate_source(str(source), config)


def test_create_output_dir_uses_sequence_without_overwrite(tmp_path):
    source = tmp_path / "paper.pdf"
    source.write_bytes(b"pdf")
    (tmp_path / "paper_识别结果").mkdir()

    output_dir = app.create_output_dir(source)

    assert output_dir.name == "paper_识别结果_2"
    assert output_dir.is_dir()


def test_save_result_writes_markdown_json_and_images(tmp_path):
    class FakeResult:
        markdown_result = "# 测试结果\n"
        json_result = [{"type": "text", "content": "测试结果"}]
        image_files = {"figure_1.png": Image.new("RGB", (8, 8), "white")}

    source = tmp_path / "材料 论文.pdf"
    output_dir = tmp_path / "result"
    output_dir.mkdir()

    output_files = app.save_result(FakeResult(), source, output_dir)

    assert output_files["markdown"].read_text(encoding="utf-8") == "# 测试结果\n"
    assert json.loads(output_files["json"].read_text(encoding="utf-8"))[0]["content"] == "测试结果"
    assert (output_dir / "imgs" / "figure_1.png").is_file()


def test_ensure_successful_result_rejects_sdk_error():
    class FakeErrorResult:
        _error = "MaaS API request failed with status 400"
        markdown_result = ""
        json_result = []

    with pytest.raises(RuntimeError, match="status 400"):
        app.ensure_successful_result(FakeErrorResult())


def test_ensure_successful_result_rejects_empty_result():
    class FakeEmptyResult:
        markdown_result = ""
        json_result = []

    with pytest.raises(app.DesktopAppError, match="空结果"):
        app.ensure_successful_result(FakeEmptyResult())


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("401 unauthorized", "API Key 无效"),
        ("429 quota exceeded", "账户额度不足"),
        ("request timed out", "识别请求超时"),
        ("connection refused", "无法连接智谱服务"),
        ("corrupt pdf", "文件可能损坏"),
    ],
)
def test_classify_ocr_error(message, expected):
    assert expected in app.classify_ocr_error(Exception(message))


def test_error_log_redacts_api_key(tmp_path, config):
    error = RuntimeError("Authorization: Bearer secret.test api_key=secret.test")

    log_path = app.write_error_log(tmp_path, Path("paper.pdf"), error, config)
    text = log_path.read_text(encoding="utf-8")

    assert "secret.test" not in text
    assert "已隐藏" in text


def test_process_sources_continues_after_failure(monkeypatch, tmp_path, config):
    import pymupdf

    first = tmp_path / "first.pdf"
    second = tmp_path / "second.pdf"
    for source in (first, second):
        document = pymupdf.open()
        document.new_page()
        document.save(source)
        document.close()

    class FakeResult:
        markdown_result = "ok"
        json_result = []
        image_files = {}

    def fake_call(source, _config):
        if source == first:
            raise RuntimeError("request timed out")
        return FakeResult()

    monkeypatch.setattr(app, "call_glm_ocr", fake_call)

    success_count, failure_count = app.process_sources([str(first), str(second)], config)

    assert (success_count, failure_count) == (1, 1)
    assert list(tmp_path.glob("first_识别结果*/错误日志.txt"))
    assert list(tmp_path.glob("second_识别结果*/second.md"))


def test_interactive_loop_exits_cleanly_on_eof(monkeypatch, config):
    def raise_eof(_prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", raise_eof)

    app.interactive_loop(config)
