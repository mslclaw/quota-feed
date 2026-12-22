# quota-feed

个人 AI 订阅用量 feed。本机脚本定时从四家订阅取数，写成 `data/quota.json`；值有变化才提交并推送（避免空 commit）。

**卡片读取地址（匿名，无需 token）：**

```
https://raw.githubusercontent.com/mslclaw/quota-feed/main/data/quota.json
```

（仓库目前为 public，卡片运行时 `host.requestJson` 不支持自定义请求头，只能匿名读。后续可换代理/私有方案时再改地址。）

## 数据来源

| provider | 来源 |
| --- | --- |
| `volc` | `arkcli usage plan --format json`（火山方舟 Agent Plan） |
| `chatgpt` | `chatgpt.com/backend-api/wham/usage`，Bearer 取 `~/.codex/auth.json` |
| `antigravity` | `agy usage --json`（剩余比例换算成已用百分比） |
| `opencode` | `opencode.ai/zen/go/v1/usage`，token 由 opencode-console CLI 现取（或 `OPENCODE_API_KEY`） |

所有时间统一为 `+08:00` 的 ISO 时间。JSON 里只有用量百分比和重置时间，没有 token、key 或金额。

## 运行

```bash
python3 collector.py             # 取数；有变化才写文件、commit、push
python3 collector.py --no-push   # 只取数写文件
python3 collector.py --force     # 即使没变化也写/推
```

定时：crontab 每 30 分钟跑一次（`5,35 * * * *`），日志写到 `cron.log`。

## data/quota.json 结构

```json
{
  "schema": 1,
  "generated_at": "2026-12-22T23:20:41+08:00",
  "providers": [
    {
      "id": "volc",
      "name": "火山方舟 Agent Plan",
      "plan": "personal · medium",
      "windows": [
        {"id": "5h", "label": "5 小时", "used_percent": 0.0, "reset_at": null}
      ]
    }
  ]
}
```

- `used_percent` 方向统一：**已用百分比**（0–100）。Antigravity 源数据是剩余比例，脚本里已取 `1 - remaining_fraction`。
- 某一家取数失败时，保留上一次成功的数据并加 `"stale": true` 和 `"error"`，不会用 0 覆盖。
- `reset_at` 为 `null` 表示该窗口没有给出重置时间（例如用量为 0 的空窗口）。
