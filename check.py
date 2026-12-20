import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

NTFY_SERVER = os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "").strip()
QUEUE_NAME = os.getenv("QUEUE_NAME", "1.2").strip()
OUTAGE_URL = os.getenv("OUTAGE_URL", "https://www.zoe.com.ua/outage/").strip()
STATE_FILE = os.getenv("STATE_FILE", "state.json").strip()

KYIV_TZ = timezone(timedelta(hours=2))
DATE_RE = re.compile(r"\b(\d{2}\.\d{2}(?:\.\d{2,4})?)\b")
TIME_RE = re.compile(r"\b([01]?\d|2[0-4]):([0-5]\d)\s*[-–—−]\s*([01]?\d|2[0-4]):([0-5]\d)\b")


def fetch_text(url: str) -> Optional[str]:
    req = Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept-Language": "uk-UA,uk;q=0.9,ru;q=0.8",
        },
    )
    try:
        with urlopen(req, timeout=20) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            return raw.decode(charset, errors="replace")
    except Exception as exc:
        print(f"Fetch error ({url}): {exc}")
        return None


def norm_date(raw: str, ref: datetime) -> str:
    parts = raw.split(".")
    day, month = int(parts[0]), int(parts[1])
    year = ref.year
    if len(parts) == 3:
        y = int(parts[2])
        year = y + 2000 if y < 100 else y
    else:
        if month == 1 and ref.month == 12:
            year += 1
        elif month == 12 and ref.month == 1:
            year -= 1
    try:
        return datetime(year, month, day).strftime("%Y-%m-%d")
    except ValueError:
        return raw


def extract_slots(text: str) -> List[str]:
    out, seen = [], set()
    for m in TIME_RE.finditer(text):
        slot = f"{int(m.group(1)):02d}:{int(m.group(2)):02d}–{int(m.group(3)):02d}:{int(m.group(4)):02d}"
        if slot not in seen:
            seen.add(slot)
            out.append(slot)
    return out


def parse_html(html: str, queue: str, now_kyiv: datetime) -> Dict[str, List[str]]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    q_re = re.compile(rf"(?<!\d){re.escape(queue).replace(r'\.', r'\s*[\.,]\s*')}(?!\d)")
    result: Dict[str, List[str]] = {}

    def add_entry(dates: List[str], slots: List[str]) -> None:
        for d in dates:
            lst = result.setdefault(d, [])
            for s in slots:
                if s not in lst:
                    lst.append(s)

    for row in soup.find_all("tr"):
        row_text = " ".join(row.get_text(" ", strip=True).split())
        if not q_re.search(row_text):
            continue
        slots = extract_slots(row_text)
        if not slots:
            continue
        parent = row.find_parent(["article", "section", "div"])
        ctx = f"{row_text} {parent.get_text(' ', strip=True)[:400]}" if parent else row_text
        dates = [norm_date(m.group(1), now_kyiv) for m in DATE_RE.finditer(ctx)]
        if not dates and "завтра" in ctx.lower():
            dates = [(now_kyiv + timedelta(days=1)).strftime("%Y-%m-%d")]
        if not dates:
            dates = [now_kyiv.strftime("%Y-%m-%d")]
        add_entry(dates, slots)

    if not result:
        for el in soup.find_all(["article", "section", "p", "li", "div"]):
            text = " ".join(el.get_text(" ", strip=True).split())
            if not text or len(text) > 1500 or not q_re.search(text):
                continue
            slots = extract_slots(text)
            if not slots:
                continue
            dates = [norm_date(m.group(1), now_kyiv) for m in DATE_RE.finditer(text)]
            if not dates and "завтра" in text.lower():
                dates = [(now_kyiv + timedelta(days=1)).strftime("%Y-%m-%d")]
            if not dates:
                dates = [now_kyiv.strftime("%Y-%m-%d")]
            add_entry(dates, slots)

    return result


def collect_schedules(base_url: str, queue: str, now_kyiv: datetime) -> Dict[str, List[str]]:
    html = fetch_text(base_url)
    if not html:
        return {}
    combined = parse_html(html, queue, now_kyiv)

    base_host = urlparse(base_url).netloc
    soup = BeautifulSoup(html, "html.parser")
    extra_urls: List[str] = []
    for a in soup.find_all("a", href=True):
        full = urljoin(base_url, a["href"])
        parsed = urlparse(full)
        if parsed.netloc == base_host and "/outage/" in parsed.path and full != base_url and full not in extra_urls:
            extra_urls.append(full)

    for sub_url in extra_urls[:3]:
        sub_html = fetch_text(sub_url)
        if sub_html:
            for d, slots in parse_html(sub_html, queue, now_kyiv).items():
                lst = combined.setdefault(d, [])
                for s in slots:
                    if s not in lst:
                        lst.append(s)

    return combined


def load_state(path: str) -> Dict[str, dict]:
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_state(path: str, state: Dict[str, dict]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def send_push(title: str, body: str, priority: str = "high") -> None:
    if not NTFY_TOPIC:
        raise RuntimeError("NTFY_TOPIC is not set")
    url = f"{NTFY_SERVER}/{NTFY_TOPIC}"
    req = Request(
        url,
        data=body.encode("utf-8"),
        method="POST",
        headers={
            "Title": title.encode("utf-8").decode("latin-1", errors="replace"),
            "X-Title": title,
            "Priority": priority,
            "Tags": "zap,electric_plug",
            "Click": OUTAGE_URL,
        },
    )
    with urlopen(req, timeout=15) as resp:
        resp.read()


def main() -> None:
    now_kyiv = datetime.now(KYIV_TZ)
    tomorrow = (now_kyiv + timedelta(days=1)).strftime("%Y-%m-%d")

    schedules = collect_schedules(OUTAGE_URL, QUEUE_NAME, now_kyiv)
    if not schedules:
        print("No schedules found.")
        return

    state = load_state(STATE_FILE)
    changed = False

    for date_key, slots in sorted(schedules.items()):
        slots_json = json.dumps(slots, ensure_ascii=False)
        digest = hashlib.sha256(slots_json.encode("utf-8")).hexdigest()
        human_date = datetime.strptime(date_key, "%Y-%m-%d").strftime("%d.%m.%Y")
        slots_text = "\n".join(f"• {s}" for s in slots) if slots else "отключений не указано"

        prev = state.get(date_key)
        if prev is None:
            state[date_key] = {"slots": slots, "hash": digest}
            changed = True
            title = f"График на завтра ({human_date}) — {QUEUE_NAME}" if date_key == tomorrow else f"График {human_date} — {QUEUE_NAME}"
            send_push(title, slots_text)
            print(f"Sent new schedule push for {date_key}")
        elif prev.get("hash") != digest:
            old_slots = prev.get("slots", [])
            old_text = "\n".join(f"• {s}" for s in old_slots) if old_slots else "пусто"
            state[date_key] = {"slots": slots, "hash": digest}
            changed = True
            send_push(
                f"Изменён график {human_date} — {QUEUE_NAME}",
                f"Было:\n{old_text}\n\nСтало:\n{slots_text}",
            )
            print(f"Sent updated schedule push for {date_key}")

    if changed:
        save_state(STATE_FILE, state)


if __name__ == "__main__":
    main()
