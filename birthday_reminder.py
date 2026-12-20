#!/usr/bin/env python3
"""Automated daily birthday reminder via email (QQ / 163 / Gmail SMTP).

Zero third-party dependencies — runs cleanly on Python 3.10+ and GitHub Actions.
Data loading priority:
  1. Environment variable `BIRTHDAYS_JSON` (recommended for public repos via GitHub Secrets)
  2. Local file `birthdays.json` (git-ignored, recommended for private repos)
  3. `birthdays.example.json` (only used when running with `test` or `--dry-run`)
"""

import json
import os
import smtplib
import sys
from datetime import date, datetime, timedelta, timezone
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr
from pathlib import Path
from typing import Any

DEFAULT_SMTP_HOST = "smtp.qq.com"
DEFAULT_SMTP_PORT = 465
DEFAULT_SENDER_NAME = "生日提醒助手"
DEFAULT_ADVANCE_DAYS = 3
CST = timezone(timedelta(hours=8))


def load_birthdays(allow_example: bool = False) -> list[dict[str, str]]:
    """Load and validate birthday records from Secrets JSON or local file."""
    raw_env = os.environ.get("BIRTHDAYS_JSON", "").strip()
    if raw_env:
        data = json.loads(raw_env)
    else:
        local_file = Path("birthdays.json")
        example_file = Path("birthdays.example.json")
        if local_file.exists():
            data = json.loads(local_file.read_text(encoding="utf-8"))
        elif allow_example and example_file.exists():
            data = json.loads(example_file.read_text(encoding="utf-8"))
        else:
            raise FileNotFoundError(
                "未找到生日名单。请配置 GitHub Secret `BIRTHDAYS_JSON`，"
                "或在仓库根目录创建 `birthdays.json`（参考 `birthdays.example.json`）。"
            )

    if not isinstance(data, list):
        raise ValueError("生日名单 JSON 必须是数组格式，例如：[{\"name\": \"张三\", \"solar\": \"2005-01-15\", \"lunar\": \"腊月初六\"}]")

    valid: list[dict[str, str]] = []
    for item in data:
        name = str(item.get("name", "")).strip()
        solar = str(item.get("solar", "")).strip()
        lunar = str(item.get("lunar", "")).strip()
        if not name or len(solar) != 10 or solar[4] != "-" or solar[7] != "-":
            continue
        valid.append({"name": name, "solar": solar, "lunar": lunar})
    return valid


def parse_recipients(raw_to: str, fallback: str) -> list[str]:
    """Parse one or more comma-separated recipient email addresses."""
    source = raw_to.strip() or fallback.strip()
    return [addr.strip() for addr in source.split(",") if addr.strip()]


def send_email(subject: str, body: str) -> None:
    """Send a UTF-8 plain-text email over SMTP SSL."""
    sender = os.environ.get("SMTP_EMAIL", "").strip()
    auth_code = os.environ.get("SMTP_PASSWORD", "").strip()
    host = os.environ.get("SMTP_HOST", "").strip() or DEFAULT_SMTP_HOST
    port = int(os.environ.get("SMTP_PORT", "").strip() or DEFAULT_SMTP_PORT)
    sender_name = os.environ.get("SENDER_NAME", "").strip() or DEFAULT_SENDER_NAME
    recipients = parse_recipients(os.environ.get("TO_EMAIL", ""), sender)

    if not sender or not auth_code:
        raise RuntimeError("请先在 GitHub Secrets 中配置 SMTP_EMAIL 和 SMTP_PASSWORD。")

    msg = MIMEText(body, "plain", "utf-8")
    msg["From"] = formataddr((str(Header(sender_name, "utf-8")), sender))
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = str(Header(subject, "utf-8"))

    with smtplib.SMTP_SSL(host, port, timeout=30) as server:
        server.login(sender, auth_code)
        server.sendmail(sender, recipients, msg.as_string())

    print(f"已发送邮件至 {', '.join(recipients)}：{subject}")


def build_message(
    birthdays: list[dict[str, str]],
    mode: str,
    today_cst: date,
    advance_days: int,
) -> tuple[str | None, str | None, list[dict[str, str]]]:
    """Build email subject and body for `today`, `advance`, or `test` mode."""
    if mode == "test":
        sample = birthdays[0]
        subject = "生日提醒测试：GitHub Actions 自动发信已就绪"
        lunar_part = f"｜农历 {sample['lunar']}" if sample["lunar"] else ""
        body = (
            "你好！\n\n"
            "这是一封测试邮件，说明你的 GitHub Actions 生日提醒已配置成功。\n"
            f"正式提醒会在北京时间每天 00:00（当天）和 09:00（提前 {advance_days} 天）自动发送。\n\n"
            f"当前共加载 {len(birthdays)} 条有效生日记录。\n"
            f"示例条目：{sample['name']}｜公历 {sample['solar']}{lunar_part}"
        )
        return subject, body, [sample]

    days_ahead = advance_days if mode == "advance" else 0
    target_date = today_cst + timedelta(days=days_ahead)
    target_mmdd = target_date.strftime("%m-%d")

    matches = [b for b in birthdays if b["solar"][5:] == target_mmdd]
    if not matches:
        print(f"北京时间 {target_date}（{mode}）无匹配生日，跳过发信。")
        return None, None, []

    names_str = "、".join(p["name"] for p in matches)
    date_label = target_date.strftime("%Y年%m月%d日")
    if mode == "advance":
        subject = f"生日提醒：{advance_days}天后是 {names_str} 的生日"
        header = f"{advance_days}天后（{date_label}）是以下朋友的生日：\n"
        age_label = "即将年满"
    else:
        subject = f"生日提醒：今天是 {names_str} 的生日！"
        header = f"今天（{date_label}）是以下朋友的生日：\n"
        age_label = "今年满"

    lines = [header]
    for p in matches:
        birth_year = int(p["solar"][:4])
        age = target_date.year - birth_year
        block = (
            f"姓名：{p['name']}\n"
            f"公历生日：{p['solar']}（{age_label} {age} 岁）"
        )
        if p["lunar"]:
            block += f"\n农历生日：{p['lunar']}"
        lines.append(block + "\n")

    lines.append("记得送上祝福！")
    return subject, "\n".join(lines), matches


def main() -> None:
    args = sys.argv[1:]
    dry_run = "--dry-run" in args
    mode = next((a for a in args if a in ("today", "advance", "test")), "today")
    advance_days = int(os.environ.get("ADVANCE_DAYS", "").strip() or DEFAULT_ADVANCE_DAYS)

    birthdays = load_birthdays(allow_example=(dry_run or mode == "test"))
    if not birthdays:
        print("生日名单为空，跳过运行。")
        return

    now_cst = datetime.now(CST)
    subject, body, matches = build_message(birthdays, mode, now_cst.date(), advance_days)
    if not matches or subject is None or body is None:
        return

    if dry_run:
        print(f"[DRY-RUN] mode={mode} | count={len(birthdays)} | cst={now_cst.isoformat()}")
        print(f"Subject: {subject}\n{body}")
        return

    send_email(subject, body)


if __name__ == "__main__":
    main()
