"""GLM-OCR 拖拽版程序。

使用方法：
1. 将本程序与 ``config.ini`` 放在同一目录。
2. 双击 EXE，把 PDF 或图片拖入窗口后按回车。
3. 也可以直接把一个或多个文件拖到 EXE 图标上。
4. 识别结果会保存到源文件旁的“文件名_识别结果”目录。
"""

from __future__ import annotations

import configparser
import ctypes
import json
import logging
import os
import re
import shlex
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

SUPPORTED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
CONFIG_FILE_NAME = "config.ini"
DEFAULT_API_URL = "https://open.bigmodel.cn/api/paas/v4/layout_parsing"
DEFAULT_TIMEOUT_SECONDS = 600
DEFAULT_MAX_FILE_SIZE_MB = 200
MAX_API_PDF_SIZE_MB = 50
MAX_API_IMAGE_SIZE_MB = 10
MAX_API_PDF_PAGES = 100
EXIT_WORDS = {"q", "quit", "exit", "退出"}


class DesktopAppError(Exception):
    """可向普通用户直接展示的程序错误。"""


@dataclass(frozen=True)
class AppConfig:
    """智谱 MaaS 调用配置。"""

    api_key: str
    api_url: str = DEFAULT_API_URL
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    max_file_size_mb: int = DEFAULT_MAX_FILE_SIZE_MB


def application_dir() -> Path:
    """返回 EXE 所在目录；源码运行时返回项目根目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def load_config(config_path: Path) -> AppConfig:
    """读取并校验 INI；API Key 为空时拒绝启动 OCR。"""
    if not config_path.is_file():
        raise DesktopAppError(f"未找到配置文件：{config_path}\n请将 config.ini 放在 EXE 同一目录。")

    parser = configparser.ConfigParser(interpolation=None)
    try:
        with config_path.open("r", encoding="utf-8-sig") as config_file:
            parser.read_file(config_file)
    except (OSError, configparser.Error) as error:
        raise DesktopAppError(f"config.ini 无法读取：{error}") from error

    if not parser.has_section("GLM_OCR"):
        raise DesktopAppError("config.ini 缺少 [GLM_OCR] 配置段。")

    api_key = parser.get("GLM_OCR", "api_key", fallback="").strip()
    api_url = parser.get("GLM_OCR", "api_url", fallback=DEFAULT_API_URL).strip()
    if not api_key or api_key.lower() in {"your-api-key", "请填写"}:
        raise DesktopAppError("config.ini 中的 api_key 为空，请先填写智谱 API Key。")
    if not api_url.startswith(("https://", "http://")):
        raise DesktopAppError("config.ini 中的 api_url 必须以 http:// 或 https:// 开头。")

    timeout_seconds = _read_positive_integer(
        parser, "timeout_seconds", DEFAULT_TIMEOUT_SECONDS
    )
    max_file_size_mb = _read_positive_integer(
        parser, "max_file_size_mb", DEFAULT_MAX_FILE_SIZE_MB
    )
    return AppConfig(api_key, api_url, timeout_seconds, max_file_size_mb)


def _read_positive_integer(
    parser: configparser.ConfigParser, name: str, default: int
) -> int:
    raw_value = parser.get("GLM_OCR", name, fallback=str(default)).strip()
    try:
        value = int(raw_value)
    except ValueError as error:
        raise DesktopAppError(f"config.ini 中的 {name} 必须是整数。") from error
    if value <= 0:
        raise DesktopAppError(f"config.ini 中的 {name} 必须大于 0。")
    return value


def split_dragged_paths(text: str) -> list[str]:
    """按 Windows 命令行规则解析拖入窗口的一组文件路径。"""
    stripped = text.strip()
    if not stripped:
        return []
    if os.name != "nt":
        return shlex.split(stripped)

    command_line_to_argv = ctypes.windll.shell32.CommandLineToArgvW
    command_line_to_argv.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
    command_line_to_argv.restype = ctypes.POINTER(ctypes.c_wchar_p)
    local_free = ctypes.windll.kernel32.LocalFree
    local_free.argtypes = [ctypes.c_void_p]

    argument_count = ctypes.c_int()
    argv = command_line_to_argv(stripped, ctypes.byref(argument_count))
    if not argv:
        raise DesktopAppError("无法解析拖入的文件路径。")
    try:
        return [argv[index] for index in range(argument_count.value)]
    finally:
        local_free(argv)


def validate_source(source: str, config: AppConfig) -> Path:
    """校验文件存在性、扩展名和大小，返回绝对路径。"""
    path = Path(source.strip().strip('"')).expanduser().resolve()
    if not path.exists():
        raise DesktopAppError(f"文件不存在：{path}")
    if not path.is_file():
        raise DesktopAppError(f"拖入的路径不是文件：{path}")
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        supported = "、".join(sorted(SUPPORTED_EXTENSIONS))
        raise DesktopAppError(f"不支持 {path.suffix or '无扩展名'} 文件；支持：{supported}")

    size_bytes = path.stat().st_size
    api_size_limit = MAX_API_PDF_SIZE_MB if path.suffix.lower() == ".pdf" else MAX_API_IMAGE_SIZE_MB
    effective_size_limit = min(config.max_file_size_mb, api_size_limit)
    max_bytes = effective_size_limit * 1024 * 1024
    if size_bytes > max_bytes:
        size_mb = size_bytes / 1024 / 1024
        raise DesktopAppError(
            f"文件大小为 {size_mb:.1f} MB，超过 {effective_size_limit} MB 限制。"
        )
    if path.suffix.lower() == ".pdf":
        _validate_pdf(path)
    return path


def _validate_pdf(path: Path) -> None:
    """检查 PDF 是否可读、是否加密以及是否超过云端页数限制。"""
    try:
        import pymupdf

        with pymupdf.open(path) as document:
            if document.needs_pass:
                raise DesktopAppError("PDF 已加密，请先解除密码保护后再识别。")
            if document.page_count > MAX_API_PDF_PAGES:
                raise DesktopAppError(
                    f"PDF 共 {document.page_count} 页，超过 {MAX_API_PDF_PAGES} 页限制。"
                )
    except DesktopAppError:
        raise
    except Exception as error:
        raise DesktopAppError("PDF 无法读取，文件可能损坏或格式异常。") from error


def create_output_dir(source: Path) -> Path:
    """创建不覆盖历史结果的相邻输出目录。"""
    base_path = source.parent / f"{source.stem}_识别结果"
    candidate = base_path
    sequence = 2
    while candidate.exists():
        candidate = source.parent / f"{source.stem}_识别结果_{sequence}"
        sequence += 1
    candidate.mkdir(parents=True)
    return candidate


def call_glm_ocr(source: Path, config: AppConfig) -> Any:
    """通过官方 glmocr SDK 调用智谱 MaaS 文档解析接口。"""
    try:
        from glmocr import parse
    except ImportError as error:
        raise DesktopAppError("程序缺少 GLM-OCR 运行组件，请重新解压完整安装包。") from error

    sdk_loggers = [logging.getLogger("glmocr.api"), logging.getLogger("glmocr.maas_client")]
    previous_disabled_states = [logger.disabled for logger in sdk_loggers]
    for logger in sdk_loggers:
        logger.disabled = True
    try:
        result = parse(
            str(source),
            api_key=config.api_key,
            api_url=config.api_url,
            mode="maas",
            timeout=config.timeout_seconds,
            log_level="WARNING",
            save_layout_visualization=False,
        )
    finally:
        for logger, was_disabled in zip(sdk_loggers, previous_disabled_states):
            logger.disabled = was_disabled
    return result


def ensure_successful_result(result: Any) -> None:
    """识别 SDK 吞掉的接口异常，并拒绝没有任何内容的结果。"""
    sdk_error = getattr(result, "_error", None)
    if sdk_error:
        raise RuntimeError(str(sdk_error))
    markdown = getattr(result, "markdown_result", None) or ""
    json_result = getattr(result, "json_result", None)
    if not markdown.strip() and not json_result:
        raise DesktopAppError("智谱服务返回了空结果，请确认文件可以正常打开后重试。")


def save_result(result: Any, source: Path, output_dir: Path) -> dict[str, Path]:
    """将 SDK 结果保存为 Markdown、JSON 和可选的文档内图片。"""
    markdown = getattr(result, "markdown_result", None) or ""
    json_result = getattr(result, "json_result", None)
    markdown_path = output_dir / f"{source.stem}.md"
    json_path = output_dir / f"{source.stem}.json"

    markdown_path.write_text(markdown, encoding="utf-8")
    with json_path.open("w", encoding="utf-8") as json_file:
        if isinstance(json_result, (dict, list)):
            json.dump(json_result, json_file, ensure_ascii=False, indent=2, default=str)
        elif isinstance(json_result, str):
            json_file.write(json_result)
        else:
            json.dump(json_result, json_file, ensure_ascii=False, indent=2, default=str)

    output_files = {"markdown": markdown_path, "json": json_path}
    image_files = getattr(result, "image_files", None) or {}
    if image_files:
        images_dir = output_dir / "imgs"
        images_dir.mkdir(exist_ok=True)
        for file_name, image in image_files.items():
            safe_name = Path(str(file_name)).name
            image_path = images_dir / safe_name
            image.save(image_path)
        output_files["images"] = images_dir
    return output_files


def classify_ocr_error(error: Exception) -> str:
    """把 SDK 或网络异常转换为普通用户可执行的中文提示。"""
    message = str(error).lower()
    if any(token in message for token in ("401", "403", "unauthorized", "forbidden", "api key")):
        return "API Key 无效或没有 GLM-OCR 权限，请检查 config.ini。"
    if any(token in message for token in ("429", "quota", "balance", "余额", "额度", "rate limit")):
        return "账户额度不足或请求过于频繁，请检查智谱账户余额，稍后重试。"
    if any(token in message for token in ("timeout", "timed out", "超时")):
        return "识别请求超时，请检查网络后重试；较大的 PDF 可能需要更长时间。"
    if any(
        token in message
        for token in ("connection", "connect", "dns", "ssl", "proxy", "network", "网络")
    ):
        return "无法连接智谱服务，请检查网络、代理或防火墙设置。"
    if any(token in message for token in ("pdf", "corrupt", "damaged", "invalid image")):
        return "文件可能损坏、加密或格式异常，请尝试用阅读器重新另存后再识别。"
    return "识别失败，请查看输出目录中的错误日志。"


def redact_sensitive_text(text: str, api_key: str) -> str:
    """移除日志中的 API Key 和常见鉴权字段。"""
    redacted = text.replace(api_key, "[API_KEY已隐藏]") if api_key else text
    redacted = re.sub(
        r"(?i)(authorization\s*[:=]\s*(?:bearer\s+)?)[^\s,;]+",
        r"\1[已隐藏]",
        redacted,
    )
    return re.sub(
        r"(?i)(api[_-]?key\s*[:=]\s*)[^\s,;]+",
        r"\1[已隐藏]",
        redacted,
    )


def write_error_log(
    output_dir: Path, source: Path, error: Exception, config: AppConfig
) -> Path:
    """生成不包含完整 API Key 的诊断日志。"""
    details = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    safe_details = redact_sensitive_text(details, config.api_key)
    log_path = output_dir / "错误日志.txt"
    log_path.write_text(
        f"文件：{source}\n提示：{classify_ocr_error(error)}\n\n技术信息：\n{safe_details}",
        encoding="utf-8",
    )
    return log_path


def process_sources(sources: Iterable[str], config: AppConfig) -> tuple[int, int]:
    """依次识别文件；单个失败后继续处理剩余文件。"""
    source_list = list(sources)
    success_count = 0
    failure_count = 0
    for index, raw_source in enumerate(source_list, start=1):
        print(f"\n[{index}/{len(source_list)}] 正在检查：{raw_source}")
        output_dir: Path | None = None
        try:
            source = validate_source(raw_source, config)
            output_dir = create_output_dir(source)
            print("正在上传并识别，请耐心等待……")
            result = call_glm_ocr(source, config)
            ensure_successful_result(result)
            output_files = save_result(result, source, output_dir)
            print(f"识别完成：{output_files['markdown']}")
            success_count += 1
        except Exception as error:
            failure_count += 1
            message = str(error) if isinstance(error, DesktopAppError) else classify_ocr_error(error)
            print(f"处理失败：{message}")
            if output_dir is not None:
                source_path = Path(raw_source.strip().strip('"')).expanduser().resolve()
                log_path = write_error_log(output_dir, source_path, error, config)
                print(f"错误日志：{log_path}")
    return success_count, failure_count


def print_banner() -> None:
    """显示面向普通用户的启动说明。"""
    print("=" * 62)
    print("GLM-OCR 文档识别助手")
    print("支持 PDF、PNG、JPG、JPEG、WEBP；文件会上传到智谱服务。")
    print("识别结果将保存在原文件旁的“文件名_识别结果”目录。")
    print("=" * 62)


def interactive_loop(config: AppConfig) -> None:
    """循环接收拖入控制台的路径，直至用户主动退出。"""
    while True:
        print("\n请把一个或多个文件拖入此窗口，然后按回车。")
        try:
            raw_input = input("输入 q 可退出：").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n程序已退出。")
            return
        if raw_input.lower() in EXIT_WORDS:
            return
        try:
            sources = split_dragged_paths(raw_input)
        except Exception as error:
            print(f"路径解析失败：{error}")
            continue
        if not sources:
            print("没有检测到文件，请重新拖入。")
            continue
        success_count, failure_count = process_sources(sources, config)
        print(f"\n本次完成：成功 {success_count} 个，失败 {failure_count} 个。")


def _configure_console() -> None:
    if os.name == "nt":
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def wait_for_exit() -> None:
    """等待用户确认，同时兼容没有标准输入的自动运行环境。"""
    try:
        input("按回车键退出……")
    except (EOFError, KeyboardInterrupt):
        pass


def main() -> int:
    """加载配置并进入拖拽处理流程，返回进程退出码。"""
    _configure_console()
    print_banner()
    try:
        config = load_config(application_dir() / CONFIG_FILE_NAME)
    except DesktopAppError as error:
        print(f"\n启动失败：{error}")
        wait_for_exit()
        return 2

    arguments = sys.argv[1:]
    no_pause = "--no-pause" in arguments
    arguments = [argument for argument in arguments if argument != "--no-pause"]
    if arguments:
        success_count, failure_count = process_sources(arguments, config)
        print(f"\n全部完成：成功 {success_count} 个，失败 {failure_count} 个。")
        if not no_pause:
            wait_for_exit()
        return 1 if failure_count else 0

    interactive_loop(config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
