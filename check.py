"""네이버 예약 1~2월 취소표 감시 → 텔레그램 알림 (알림만, 자동예약 없음)"""
import json, os, sys, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BUSINESS_TYPE_ID = 13
BUSINESS_ID = "1359557"
ITEM_ID = "6566444"
START, END = date(2027, 1, 1), date(2027, 2, 28)
STATE = Path("state.json")
KST = timezone(timedelta(hours=9))
PAGE = f"https://m.booking.naver.com/booking/{BUSINESS_TYPE_ID}/bizes/{BUSINESS_ID}/items/{ITEM_ID}"

QUERY = """
query %s($scheduleParams: ScheduleParams) {
  schedule(input: $scheduleParams) { bizItemSchedule { %s } }
}"""


def fetch(kind, fields, start, end):
    body = {
        "operationName": kind,
        "query": QUERY % (kind, fields),
        "variables": {"scheduleParams": {
            "businessId": BUSINESS_ID, "businessTypeId": BUSINESS_TYPE_ID, "bizItemId": ITEM_ID,
            "startDateTime": f"{start}T00:00:00", "endDateTime": f"{end}T23:59:59"}},
    }
    req = urllib.request.Request(
        f"https://m.booking.naver.com/graphql?opName={kind}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Referer": PAGE,
                 "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15"})
    with urllib.request.urlopen(req, timeout=20) as res:
        data = json.load(res)
    if data.get("errors"):
        raise RuntimeError(str(data["errors"])[:500])
    return data["data"]["schedule"]["bizItemSchedule"]


def remain(slot, stock_key, count_key):
    stock = slot.get(stock_key)
    return 0 if stock is None else stock - (slot.get(count_key) or 0)


def open_slots():
    """예약 가능한 날짜/시간 목록"""
    today = datetime.now(KST).date()
    start = max(START, today)
    if start > END:
        return [], {}
    raw = fetch("schedule", "daily { date }", start, END)["daily"]["date"] or {}
    found = []
    for day, d in sorted(raw.items()):
        if not (start.isoformat() <= day <= END.isoformat()):
            continue
        if not (d.get("isBusinessDay") and d.get("isSaleDay")):
            continue
        # stock이 비어 있으면 시간 단위 상품일 수 있음
        if d.get("stock") is None:
            found += hourly(day)
        elif remain(d, "stock", "bookingCount") > 0:
            found.append(day)
    return found, raw


def hourly(day):
    fields = ("hourly { unitStartTime unitStock unitBookingCount stock bookingCount "
              "isUnitBusinessDay isUnitSaleDay }")
    rows = fetch("hourlySchedule", fields, day, day)["hourly"] or []
    out = []
    for r in rows:
        if r.get("isUnitBusinessDay") is False or r.get("isUnitSaleDay") is False:
            continue
        if r.get("unitStock") is not None:
            left = remain(r, "unitStock", "unitBookingCount")
        else:
            left = remain(r, "stock", "bookingCount")
        t = str(r.get("unitStartTime") or "")
        if left > 0 and t.startswith(day):
            out.append(t[:16].replace("T", " "))
    return out


def label(s):
    d = date.fromisoformat(s[:10])
    return f"{d.month}/{d.day}({'월화수목금토일'[d.weekday()]}){s[10:]}"


def send(text):
    token, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    data = urllib.parse.urlencode({"chat_id": chat, "text": text[:4000],
                                   "disable_web_page_preview": "true"}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=20)


def main():
    if "--test" in sys.argv:
        d = date(2027, 1, 2)
        hourly_fields = ("hourly { unitStartTime unitStock unitBookingCount stock "
                         "bookingCount isUnitBusinessDay isUnitSaleDay }")
        for kind, fields in [("schedule", "daily { date }"), ("hourlySchedule", hourly_fields)]:
            try:
                send(kind + "\n" + json.dumps(fetch(kind, fields, d, d), ensure_ascii=False))
            except Exception as e:
                send(f"{kind} 오류: {e}")
        return
    test = "--test" in sys.argv
    try:
        state = json.loads(STATE.read_text())
    except (OSError, ValueError):
        state = {"open": [], "errors": 0}
    try:
        now, raw = open_slots()
    except Exception as e:
        state["errors"] += 1
        STATE.write_text(json.dumps(state))
        print("조회 실패:", e)
        if test or state["errors"] == 3:
            send(f"⚠️ 예약 조회 실패\n{e}"[:1000])
        sys.exit(1)

    print("조회된 날짜 수:", len(raw), "/ 예약 가능:", now)
    if test:
        send(f"🔎 테스트\n조회된 날짜 {len(raw)}일, 예약 가능 {len(now)}건\n"
             + "\n".join(map(label, now[:50])) + f"\n{PAGE}")
        return

    new = [s for s in now if s not in state["open"]]
    if new:
        send("🎉 취소표(빈자리) 발견!\n" + "\n".join(map(label, new[:50]))
             + f"\n{PAGE}?startDate={new[0][:10]}")
    STATE.write_text(json.dumps({"open": now, "errors": 0}))


if __name__ == "__main__":
    main()
