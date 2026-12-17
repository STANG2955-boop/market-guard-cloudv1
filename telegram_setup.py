#!/usr/bin/env python3
"""Safely discover the Telegram chat_id for a bot.

The bot token is requested with hidden input and is never printed or saved.
First open the bot in Telegram and press Start (or send /start), then run this
script. For a group, add the bot to the group and send /start in that group.
"""
import getpass
import json
import sys
import urllib.error
import urllib.parse
import urllib.request


def api(token: str, method: str, params=None):
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = urllib.parse.urlencode(params or {}).encode() if params else None
    req = urllib.request.Request(url, data=data)
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        try:
            detail = json.loads(detail).get("description", detail)
        except Exception:
            pass
        raise RuntimeError(f"Telegram HTTP {exc.code}: {detail}") from None
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description", "Telegram API error"))
    return payload["result"]


def main():
    print("Market Guard - Telegram connection check")
    token = getpass.getpass("วาง TELEGRAM_BOT_TOKEN (จะไม่แสดงบนหน้าจอ): ").strip()
    if not token:
        print("8847261591:AAGT8SRReDP8CFiPXCxcrOae6B1XZvH-XrY")
        return 2

    try:
        me = api(token, "getMe")
        print(f"เชื่อมต่อบอทได้: @{me.get('username', 'unknown')}")

        updates = api(token, "getUpdates", {"timeout": 0, "allowed_updates": json.dumps(["message", "channel_post"])})
        chats = {}
        for update in updates:
            msg = update.get("message") or update.get("channel_post")
            if not msg:
                continue
            chat = msg.get("chat", {})
            cid = chat.get("id")
            if cid is not None:
                chats[str(cid)] = {
                    "type": chat.get("type", "unknown"),
                    "title": chat.get("title") or chat.get("username") or chat.get("first_name") or "Telegram chat",
                }

        if not chats:
            print("\nยังไม่พบแชตที่ส่งข้อความถึงบอท")
            print("1) เปิดแชตส่วนตัวกับบอทตัวนี้ แล้วกด Start หรือส่ง /start")
            print("2) กลับมารันสคริปต์นี้อีกครั้ง")
            print("สำหรับกลุ่ม: เพิ่มบอทเข้ากลุ่ม แล้วส่ง /start ในกลุ่ม")
            return 1

        print("\nพบ Chat ID ต่อไปนี้ (นำ ID ที่ต้องการไปใส่ใน GitHub Secret TELEGRAM_CHAT_ID):")
        for cid, info in chats.items():
            print(f"- {info['title']} [{info['type']}]: {cid}")
        print("\nToken ไม่ได้ถูกบันทึกหรือแสดงผล")
        return 0
    except Exception as exc:
        print(f"ตรวจสอบไม่สำเร็จ: {exc}")
        print("ถ้าขึ้น 401 ให้ตรวจว่า Token ถูกต้องและเป็น Token ของบอทตัวเดียวกับที่กด Start")
        return 2


if __name__ == "__main__":
    sys.exit(main())
