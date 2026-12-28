#!/usr/bin/env python3
"""Fetch AI subscription quota / usage from local CLIs and APIs, then push data/quota.json to GitHub."""

import argparse
import datetime
import fcntl
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data" / "quota.json"
TZ = datetime.timezone(datetime.timedelta(hours=8))
HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/141.0 Safari/537.36"
)
OPENCODE_TOKEN_CLI = HOME / ".local/share/opencode-console/cli/opencode-console"


def now():
    return datetime.datetime.now(TZ)


def to_local(value):
    """Normalize epoch seconds / ISO string into +08:00 ISO string."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        if abs(value) >= 1e11:  # epoch milliseconds
            value = value / 1000.0
        dt = datetime.datetime.fromtimestamp(value, datetime.timezone.utc)
    else:
        s = str(value).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ).isoformat(timespec="seconds")


def find_bin(name, *candidates):
    for c in candidates:
        if c and Path(c).exists():
            return c
    found = shutil.which(name)
    if found:
        return found
    raise FileNotFoundError(f"{name} not found")


def run_json(cmd, timeout=90, env=None):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    if p.returncode != 0:
        err = (p.stderr or p.stdout or "").strip().replace("\n", " ")
        raise RuntimeError(f"{Path(cmd[0]).name} exit {p.returncode}: {err[:180]}")
    return json.loads(p.stdout)


def http_json(url, headers, timeout=30):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def window(wid, label, used_percent, reset_at):
    try:
        used = float(used_percent)
    except (TypeError, ValueError):
        used = 0.0
    return {
        "id": wid,
        "label": label,
        "used_percent": round(used, 2),
        "reset_at": to_local(reset_at),
    }


# ---------------------------------------------------------------- providers


def fetch_volc():
    binary = find_bin("arkcli", str(HOME / ".npm-global/bin/arkcli"))
    d = run_json([binary, "usage", "plan", "--format", "json"])
    items = d.get("items") or []
    if not items:
        raise RuntimeError("no items in arkcli output")
    it = items[0]
    labels = {"5h": "5 小时", "weekly": "周额度", "monthly": "月额度"}
    wins = []
    for p in it.get("periods", []):
        lab = p.get("label", "")
        # arkcli 的 percent 已经是百分数（0–100），不要乘 100
        wins.append(window(lab, labels.get(lab, lab), p.get("percent", 0), p.get("reset_at")))
    plan = " · ".join(x for x in (it.get("edition"), it.get("tier")) if x)
    return {"id": "volc", "name": "火山方舟 Agent Plan", "plan": plan, "windows": wins}


def fetch_chatgpt():
    auth_path = HOME / ".codex/auth.json"
    auth = json.loads(auth_path.read_text())
    tok = (auth.get("tokens") or {}).get("access_token")
    if not tok:
        raise RuntimeError("no access_token in ~/.codex/auth.json")
    d = http_json(
        "https://chatgpt.com/backend-api/wham/usage",
        {"Authorization": "Bearer " + tok, "User-Agent": UA, "Accept": "application/json"},
    )
    rl = d.get("rate_limit") or {}

    def make(obj, fallback_id, fallback_label):
        secs = obj.get("limit_window_seconds")
        if secs == 18000:
            wid, lab = "5h", "5 小时"
        elif secs == 604800:
            wid, lab = "weekly", "周额度"
        else:
            wid, lab = fallback_id, fallback_label
        return window(wid, lab, obj.get("used_percent", 0), obj.get("reset_at"))

    wins = []
    if rl.get("primary_window"):
        wins.append(make(rl["primary_window"], "primary", "主窗口"))
    if rl.get("secondary_window"):
        wins.append(make(rl["secondary_window"], "secondary", "次窗口"))
    plan = d.get("plan_type") or ""
    name = "ChatGPT Plus" if plan == "plus" else f"ChatGPT ({plan})"
    return {"id": "chatgpt", "name": name, "plan": plan, "windows": wins}


def fetch_antigravity():
    binary = find_bin("agy", str(HOME / ".local/bin/agy"))
    d = run_json([binary, "usage", "--json"])
    data = (d.get("command") or {}).get("data") or {}
    groups = data.get("groups") or []
    short = {"Gemini Models": "Gemini", "Claude and GPT models": "Claude & GPT"}
    wins = []
    for g in groups:
        gname = short.get(g.get("name"), g.get("name") or "Antigravity")
        for b in g.get("buckets") or []:
            w = b.get("window") or ""
            wtxt = {"weekly": "周", "5h": "5 小时"}.get(w, w)
            rem = b.get("remaining_fraction")
            # agy 给的是剩余比例，统一换算成已用百分比
            used = 0.0 if rem is None else (1 - float(rem)) * 100
            wins.append(window(b.get("id") or w, f"{gname} · {wtxt}", used, b.get("reset_time")))
    if not wins:
        raise RuntimeError("no buckets in agy usage output")
    return {"id": "antigravity", "name": "Antigravity", "plan": "Google Antigravity", "windows": wins}


def opencode_token():
    tok = os.environ.get("OPENCODE_API_KEY")
    if tok:
        return tok
    if OPENCODE_TOKEN_CLI.exists():
        p = subprocess.run(
            [str(OPENCODE_TOKEN_CLI), "token", "--json", "--harness", "HermesAgent/1.0.8"],
            capture_output=True,
            text=True,
            timeout=40,
        )
        if p.returncode == 0:
            j = json.loads(p.stdout)
            tok = j.get("access_token") or j.get("token")
            if tok:
                return tok
    raise RuntimeError("no OpenCode token (OPENCODE_API_KEY unset, token cmd failed)")


def fetch_opencode():
    tok = opencode_token()
    d = http_json(
        "https://opencode.ai/zen/go/v1/usage",
        {"Authorization": "Bearer " + tok, "User-Agent": UA, "Accept": "application/json"},
    )
    u = d.get("usage") or {}
    mapping = {
        "rolling": ("5h", "滚动 5 小时"),
        "weekly": ("weekly", "周额度"),
        "monthly": ("monthly", "月额度"),
    }
    wins = []
    for key, (wid, lab) in mapping.items():
        o = u.get(key)
        if not o:
            continue
        # OpenCode Go 的 percent 是已用百分比（0–100）
        wins.append(window(wid, lab, o.get("percent", 0), o.get("resetsAt")))
    if not wins:
        raise RuntimeError("no usage windows in OpenCode response")
    return {"id": "opencode", "name": "OpenCode Go", "plan": "Go", "windows": wins}


def fetch_bailian():
    binary = find_bin("bl", str(HOME / ".local/bin/bl"), str(HOME / ".npm-global/bin/bl"))
    env = dict(
        os.environ,
        DO_NOT_TRACK="1",
        NO_COLOR="1",
        BAILIAN_CALLER_TYPE="agent",
        BAILIAN_CALLER_NAME="hermes",
        BAILIAN_SKILL_NAME="bailian-cli",
    )
    d = run_json(
        [binary, "usage", "token-plan", "--config", "token-plan", "--output", "json", "--timeout", "25"],
        timeout=75,
        env=env,
    )
    used = d.get("per1MonthPercentage")
    if used is None:
        if d.get("hasQuotaData") is False:
            raise RuntimeError("无配额窗口（订阅到期或未生效）")
        raise RuntimeError("缺少 per1MonthPercentage")
    # per1MonthPercentage 是比例（0.053 = 5.3%），换算成已用百分比；重置时间是毫秒时间戳
    wins = [window("monthly", "本月 Credits", float(used) * 100, d.get("per1MonthResetTime"))]
    return {"id": "bailian", "name": "阿里云百炼", "plan": "Token Plan", "windows": wins}


PROVIDERS = [
    ("volc", fetch_volc),
    ("chatgpt", fetch_chatgpt),
    ("antigravity", fetch_antigravity),
    ("opencode", fetch_opencode),
    ("bailian", fetch_bailian),
]


# ---------------------------------------------------------------- merge + push


def load_prev():
    try:
        return json.loads(DATA.read_text())
    except Exception:
        return None


def meaningful(doc):
    """Compare only the parts that should trigger a new commit."""
    keep = ("id", "name", "plan", "windows", "stale")
    return json.dumps(
        [{k: p.get(k) for k in keep if k in p} for p in doc.get("providers", [])],
        sort_keys=True,
        ensure_ascii=False,
    )


def sanitize_error(msg):
    """Public repo: strip home paths, URLs and token-like fragments from error text."""
    msg = str(msg).replace(str(HOME), "~")
    msg = re.sub(r"https?://\S+", "<url>", msg)
    msg = re.sub(r"(?i)(bearer|token|key|secret|password)[=: ]+\S+", r"\1=<redacted>", msg)
    return msg[:160]


def collect(prev):
    prev_by_id = {p.get("id"): p for p in (prev or {}).get("providers", [])}
    providers = []
    for pid, fn in PROVIDERS:
        try:
            providers.append(fn())
        except Exception as e:  # one provider failing should not wipe the others
            msg = sanitize_error(f"{type(e).__name__}: {e}")
            old = prev_by_id.get(pid)
            if old:
                keep = dict(old)
                keep["stale"] = True
                keep["error"] = msg
                providers.append(keep)
            else:
                providers.append({"id": pid, "name": pid, "windows": [], "stale": True, "error": msg})
            print(f"[warn] {pid}: {msg}", file=sys.stderr)
    return {"schema": 1, "generated_at": now().isoformat(timespec="seconds"), "providers": providers}


def git(*args, check=False):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=check)


def commit_and_push(message):
    if git("diff", "--cached", "--quiet").returncode == 0:
        return False
    git("-c", "user.name=quota-feed", "-c", "user.email=mslclaw@users.noreply.github.com",
        "commit", "-m", message, check=True)
    p = git("push", "origin", "HEAD")
    if p.returncode != 0:
        git("pull", "--rebase", "origin", "main")
        p = git("push", "origin", "HEAD")
    if p.returncode != 0:
        raise RuntimeError("git push failed: " + (p.stderr or p.stdout).strip()[:300])
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-push", action="store_true", help="collect and write, do not commit/push")
    ap.add_argument("--force", action="store_true", help="write/push even if nothing changed")
    args = ap.parse_args()

    lock_path = ROOT / ".collector.lock"
    lock_fh = open(lock_path, "w")
    try:
        fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"[{now().isoformat(timespec='seconds')}] another collector is running; skip")
        return 0

    prev = load_prev()
    doc = collect(prev)

    if prev and not args.force and meaningful(prev) == meaningful(doc):
        print(f"[{now().isoformat(timespec='seconds')}] unchanged; nothing to push")
        return 0

    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")

    parts = []
    for p in doc["providers"]:
        vals = ",".join(str(w.get("used_percent")) + "%" for w in p.get("windows", []))
        parts.append(p["id"] + "=" + vals)
    summary = "; ".join(parts)
    print(f"[{doc['generated_at']}] updated: {summary}")

    if args.no_push:
        return 0

    git("add", "data/quota.json")
    msg = "quota: refresh " + doc["generated_at"]
    if commit_and_push(msg):
        print("[pushed] " + msg)
    else:
        print("[skip] no staged change")
    return 0


if __name__ == "__main__":
    sys.exit(main())
