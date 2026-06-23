# GLM-OCR MCP Troubleshooting

Read this document only when the MCP tool fails, cannot authenticate, or cannot reach a GLM-OCR backend.

## Choose One Runtime Mode

This MCP supports two practical ways to run GLM-OCR:

1. **Z.ai MaaS API** — easiest path, no local GPU.
2. **Self-hosted GLM-OCR** — local or private GPU server using the GLM-OCR SDK Server, vLLM, or SGLang.

If you only want the tool to parse papers into Markdown quickly, use MaaS first.

## MaaS API Setup

Use this when `parse_paper_pdf` returns `MISSING_API_KEY`, `AUTHENTICATION_FAILED`, or `RATE_LIMITED`.

### 1. Get an API key

1. Open the Zhipu / BigModel platform: <https://open.bigmodel.cn>
2. Sign in or create an account.
3. Go to the API key management page: <https://www.bigmodel.cn/usercenter/proj-mgmt/apikeys>
4. Create or copy a project API key.
5. Keep the key private. Do not paste it into source files or commit it.

### 2. Set the key for the MCP process

PowerShell:

```powershell
$env:ZHIPU_API_KEY="your-zhipu-api-key"
```

MCP client config:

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

### 3. Call the tool

Use:

```json
{
  "source": "D:\\papers\\paper.pdf",
  "source_type": "file",
  "backend": "maas",
  "output_dir": "D:\\papers\\paper_ocr",
  "include_layout": true
}
```

Expected outputs:

- `paper.md` in `output_dir`
- `layout.json` if `include_layout=true`
- Markdown also returned directly in the MCP response

## Self-hosted Setup

Use self-hosting when documents cannot leave your environment, you need private deployment, or MaaS quota/latency is unsuitable.

### 本地运行条件

GLM-OCR 约有 0.9B 参数，Hugging Face BF16 权重约为 2.47 GiB，Ollama 模型约为 2.07 GiB。建议配置如下：

- NVIDIA 显卡，显存不低于 8 GB；12 GB 及以上更适合处理复杂页面和较长输出。
- 系统内存不低于 16 GB，推荐 32 GB。
- 模型、Python 环境和缓存至少预留 15 GB 磁盘空间。
- Python 3.10 至 3.13。
- Windows 优先使用 Ollama；vLLM 和 SGLang 更适合 Linux 或 WSL2。

使用以下命令检查 Windows 硬件：

```powershell
nvidia-smi
Get-CimInstance Win32_ComputerSystem |
  Select-Object @{N='TotalPhysicalMemoryGiB';E={[math]::Round($_.TotalPhysicalMemory/1GB,2)}}
Get-PSDrive -PSProvider FileSystem
```

### 方案 A：Windows + Ollama + SDK Server（推荐）

此方案使用 Ollama 运行模型，由官方 GLM-OCR SDK Server 完成版面分析和结果格式化，再由本 MCP 通过 `sdk_server` 后端调用。模型和文档均可留在本机，不需要智谱 API Key。

#### 1. 安装 Ollama 并下载模型

从 <https://ollama.com/download/windows> 安装 Ollama，然后打开新的 PowerShell：

```powershell
ollama pull glm-ocr:latest
ollama list
```

Ollama 默认把模型保存到用户目录。如果希望保存到其他磁盘，可在下载前设置用户环境变量并重启 Ollama：

```powershell
New-Item -ItemType Directory -Force D:\models\ollama
[Environment]::SetEnvironmentVariable("OLLAMA_MODELS", "D:\models\ollama", "User")
```

#### 2. 创建独立的 SDK Server 环境

不要直接修改本 MCP 的虚拟环境。独立环境便于升级或卸载本地推理依赖：

```powershell
New-Item -ItemType Directory -Force D:\program\glm-ocr-local
python -m venv D:\program\glm-ocr-local\.venv
D:\program\glm-ocr-local\.venv\Scripts\python.exe -m pip install --upgrade pip
D:\program\glm-ocr-local\.venv\Scripts\python.exe -m pip install "glmocr[selfhosted,server]"
```

#### 3. 创建 SDK Server 配置

新建 `D:\program\glm-ocr-local\config.yaml`：

```yaml
server:
  host: 127.0.0.1
  port: 5002

pipeline:
  maas:
    enabled: false

  ocr_api:
    api_host: 127.0.0.1
    api_port: 11434
    api_path: /api/generate
    api_mode: ollama_generate
    model: glm-ocr:latest
    request_timeout: 300

  max_workers: 2

  layout:
    device: cpu
    batch_size: 1
```

单显卡环境建议让版面检测在 CPU 上运行，将显存留给 GLM-OCR。首次启动时还会下载 PP-DocLayoutV3 版面模型。

#### 4. 启动并验证 SDK Server

先确认 Ollama 正在运行，再启动 SDK Server：

```powershell
D:\program\glm-ocr-local\.venv\Scripts\python.exe `
  -m glmocr.server `
  --config D:\program\glm-ocr-local\config.yaml
```

保持该窗口运行，在另一个 PowerShell 中检查服务：

```powershell
Invoke-RestMethod http://127.0.0.1:5002/health
```

使用本地图片进行完整测试：

```powershell
$body = @{
  images = @("D:\test\sample.png")
} | ConvertTo-Json

Invoke-RestMethod `
  -Uri http://127.0.0.1:5002/glmocr/parse `
  -Method Post `
  -ContentType "application/json" `
  -Body $body
```

#### 5. 连接本 MCP

在 MCP 客户端配置中，为已有的 GLM-OCR MCP 环境变量增加：

```toml
[mcp_servers.glm-ocr.env]
GLM_OCR_API_URL = "http://127.0.0.1:5002/glmocr/parse"
GLM_OCR_TIMEOUT = "600"
```

如果该配置节已经存在，只添加两个变量，不要重复创建配置节。原有 `ZHIPU_API_KEY` 可以保留，使 `maas` 与本地模式并存。修改后重启 MCP 客户端。

调用本地 SDK Server：

```json
{
  "source": "D:\\papers\\paper.pdf",
  "source_type": "file",
  "backend": "sdk_server",
  "output_dir": "D:\\papers\\paper_ocr",
  "include_layout": true
}
```

健康检查中的 `configured_backends.sdk_server` 应为 `true`。

#### 6. 显存或速度调整

出现显存不足、请求超时或 Ollama 返回 5xx 时，按顺序调整：

1. 关闭占用显卡的游戏、渲染程序和浏览器硬件加速页面。
2. 将 `pipeline.max_workers` 从 `2` 降为 `1`。
3. 保持 `pipeline.layout.device: cpu` 和 `batch_size: 1`。
4. 对超大 PDF 先拆分页面，或把 PDF 渲染分辨率降至 150 DPI。
5. 增大 MCP 的 `GLM_OCR_TIMEOUT`。

### 方案 B：通用 GLM-OCR SDK Server

如果模型服务已经部署在其他 GPU 机器上的 vLLM 或 SGLang，可只安装 SDK Server：

```bash
pip install "glmocr[selfhosted,server]"
python -m glmocr.server --config config.yaml --log-level INFO
```

服务默认接口为 `http://localhost:5002/glmocr/parse`。将 `config.yaml` 中的 `pipeline.ocr_api` 指向实际模型服务，然后按照方案 A 的第 5 步连接 MCP。

### 方案 C：vLLM

Use this when you want to run the GLM-OCR model directly behind an OpenAI-compatible vLLM service.

Install or pull vLLM according to your environment. The official GLM-OCR README gives this launch shape:

```bash
pip install "transformers>=5.3.0"
vllm serve zai-org/GLM-OCR \
  --port 8080 \
  --speculative-config '{"method": "mtp", "num_speculative_tokens": 3}' \
  --served-model-name glm-ocr
```

For large PDFs, tune vLLM memory flags such as `--max-model-len` and `--gpu-memory-utilization`.

Configure this MCP:

```powershell
$env:GLM_OCR_API_HOST="localhost"
$env:GLM_OCR_API_PORT="8080"
```

Call:

```json
{
  "source": "D:\\papers\\paper.pdf",
  "source_type": "file",
  "backend": "self_hosted"
}
```

### 方案 D：SGLang

Use this when SGLang is your preferred serving stack.

The official GLM-OCR README gives this launch shape:

```bash
SGLANG_ENABLE_SPEC_V2=1 sglang serve \
  --model-path zai-org/GLM-OCR \
  --port 8080 \
  --speculative-algorithm NEXTN \
  --speculative-num-steps 3 \
  --speculative-eagle-topk 1 \
  --speculative-num-draft-tokens 4 \
  --served-model-name glm-ocr
```

For large PDFs, tune SGLang memory flags such as `--context-len` and `--mem-fraction-static`.

Configure this MCP the same way as vLLM:

```powershell
$env:GLM_OCR_API_HOST="localhost"
$env:GLM_OCR_API_PORT="8080"
```

## Common Error Codes

| Error code | Meaning | Fix |
| --- | --- | --- |
| `MISSING_API_KEY` | `backend=maas` has no `ZHIPU_API_KEY`. | Create a Z.ai key and set `ZHIPU_API_KEY`. |
| `AUTHENTICATION_FAILED` | Key is invalid, expired, or has no access. | Regenerate/check the key in BigModel console. |
| `RATE_LIMITED` | API quota or request rate exceeded. | Wait, reduce concurrency, or check quota. |
| `FILE_NOT_FOUND` | Local source path does not exist. | Pass an absolute existing file path. |
| `UNSUPPORTED_FILE_TYPE` | File extension is not supported. | Use `.pdf`, `.png`, `.jpg`, `.jpeg`, or `.webp`. |
| `FILE_TOO_LARGE` | File exceeds `max_file_size_mb`. | Compress/split PDF or raise `max_file_size_mb`. |
| `MISSING_BACKEND_CONFIG` | Self-hosted backend env vars are missing. | Set `GLM_OCR_API_URL` for SDK Server or `GLM_OCR_API_HOST` for vLLM/SGLang. |
| `BACKEND_UNREACHABLE` | Local service cannot be reached. | Check host, port, firewall, and server logs. |
| `OCR_TIMEOUT` | OCR request took too long. | Set `GLM_OCR_TIMEOUT`, split PDF, or tune serving resources. |
| `DEPENDENCY_MISSING` | Python package missing. | Run `pip install -e .` or `pip install -e .[selfhosted]`. |

## Quick Health Check

Ask the MCP client to call:

```json
{
  "tool": "health_check",
  "arguments": {}
}
```

Check:

- `glmocr_available=true`
- `configured_backends.maas=true` for MaaS
- `configured_backends.sdk_server=true` for SDK Server
- `configured_backends.self_hosted=true` for vLLM/SGLang

## References

- GLM-OCR GitHub: <https://github.com/zai-org/GLM-OCR>
- GLM-OCR Hugging Face: <https://huggingface.co/zai-org/GLM-OCR>
- Z.ai GLM-OCR API guide: <https://docs.z.ai/guides/vlm/glm-ocr>
- BigModel API keys: <https://www.bigmodel.cn/usercenter/proj-mgmt/apikeys>
