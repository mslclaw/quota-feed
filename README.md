# quota-feed

个人 AI 订阅用量 feed。本机脚本定时从五家订阅取数，写成 `data/quota.json`；值有变化才提交并推送（避免空 commit）。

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
| `bailian` | `bl usage token-plan --config token-plan --output json`（阿里云百炼 Token Plan，`per1MonthPercentage` 是比例，×100 得已用百分比；主账号 OAuth 会话） |

所有时间统一为 `+08:00` 的 ISO 时间。JSON 里只有用量百分比和重置时间，没有 token、key 或金额。

### 公开仓库的注意事项

`data/quota.json` 是公开可读的，所以：

- 只放用量百分比、重置时间、套餐名，不放账号、key、金额、原始响应。
- 失败时的 `error` 文案先经 `sanitize_error()` 处理：家目录替换成 `~`，URL 与 token/key 片段抹掉，再截断到 160 字符。
- `.env`、`*.log`、`.collector.lock` 都在 `.gitignore` 里，`cron.log` 不进仓库。

## 运行

```bash
python3 collector.py             # 取数；有变化才写文件、commit、push
python3 collector.py --no-push   # 只取数写文件
python3 collector.py --force     # 即使没变化也写/推
```

定时：crontab 每 10 分钟跑一次（`2-59/10 * * * *`），日志写到 `cron.log`。采集脚本自带文件锁（`.collector.lock`），上一轮没跑完时下一轮直接跳过，不会并发提交。

注意：`raw.githubusercontent.com` 的 CDN 缓存约 5 分钟，所以卡片看到的数据最坏延迟约 15 分钟（采集间隔 10 分钟 + CDN 5 分钟）。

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
