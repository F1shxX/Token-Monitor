# 通用 API Token 监测器

这是一个本地 Windows 桌面小工具，用来定时监测不同 API、不同端点返回的 token / billing / request 数据。

## 运行

```powershell
cd D:\codex\token-monitor
py token_monitor.py
```

## 配置

编辑 `endpoints.json`，每个端点支持：

- `name`: 显示名称
- `url`: usage 或 billing 接口地址
- `method`: `GET` 或 `POST`
- `headers`: 请求头，可使用环境变量，例如 `%OPENAI_ADMIN_KEY%`
- `query`: URL 查询参数
- `body`: POST JSON 请求体
- `refresh_seconds`: 自动刷新间隔
- `metrics`: 显示指标，格式为 `"显示名": "JSON.字段.路径"`
- 指标路径支持简单聚合：`data|count`、`items|sum`、`items|sum:usage.total_tokens`

示例：

```json
{
  "name": "某平台用量",
  "url": "https://api.example.com/v1/usage",
  "headers": {
    "Authorization": "Bearer %MY_API_KEY%"
  },
  "refresh_seconds": 60,
  "metrics": {
    "总 tokens": "usage.total_tokens",
    "费用": "billing.total"
  }
}
```

## API Key

不要把密钥直接写进配置文件。建议在 PowerShell 中设置环境变量：

```powershell
$env:MY_API_KEY="你的密钥"
py token_monitor.py
```

如果要永久设置：

```powershell
setx MY_API_KEY "你的密钥"
```

重新打开终端后生效。

## 打包 exe

```powershell
cd D:\codex\token-monitor
.\build_exe.ps1
```

生成文件在：

```text
D:\codex\token-monitor\dist\TokenMonitor.exe
```

## 注意

不同平台的 token 用量接口格式不一样，所以这个工具采用“通用 JSON 字段路径”的方式。只要平台提供 usage/billing JSON 接口，就可以通过配置接入。
