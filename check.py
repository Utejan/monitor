import os
import json
import urllib.request
import urllib.error
from datetime import datetime

# Настройки
URL = "https://www.zoe.com.ua/outages/"
# Если топик задан в секретах GitHub, берется он. Если нет — замените на ваш топик-нейм ntfy
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "ваш_ntfy_топик")
STATE_FILE = "state.json"

def send_ntfy_notification(message):
    try:
        url = f"https://ntfy.sh/{NTFY_TOPIC}"
        data = message.encode('utf-8')
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                'Content-Type': 'text/plain; charset=utf-8',
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
            },
            method='POST'
        )
        with urllib.request.urlopen(req, timeout=10) as response:
            pass
    except Exception as e:
        print(f"Ошибка отправки в ntfy: {e}")

def main():
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
        'Accept-Language': 'uk-UA,uk;q=0.9,en;q=0.8'
    }
    
    req = urllib.request.Request(URL, headers=headers)
    
    try:
        # Увеличенный таймаут 30 секунд
        with urllib.request.urlopen(req, timeout=30) as response:
            html = response.read().decode('utf-8')
    except urllib.error.URLError as e:
        print(f"Ошибка сети: {e}")
        # Если сайт лежит, можно отправить алерт об ошибке
        send_ntfy_notification("⚠️ Ошибка подключения к сайту ЗОЭ")
        return
    except Exception as e:
        print(f"Неизвестная ошибка: {e}")
        return

    # Логика определения отключения (проверка наличия ключевых слов на странице)
    # Если на сайте появляется информация об ограничениях, is_outage станет True
    is_outage = any(keyword in html.lower() for keyword in ["обмеження", "графік", "відключення", "черг"])

    # Загружаем предыдущее состояние
    previous_state = {}
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                previous_state = json.load(f)
        except Exception:
            pass

    # Сравниваем: отправляем алерт только если статус изменился
    prev_status = previous_state.get("is_outage")
    
    if prev_status is not None and prev_status != is_outage:
        if is_outage:
            message = f"🚨 ВНИМАНИЕ: ЗОЭ сообщает об ограничениях / графиках отключений! (Проверка: {datetime.now().strftime('%H:%M:%S')})"
        else:
            message = f"✅ Свет по графику восстановлен. (Проверка: {datetime.now().strftime('%H:%M:%S')})"
        
        print("Отправка уведомления:", message)
        send_ntfy_notification(message)
    elif prev_status is None:
        # Первичный запуск, просто фиксируем текущее состояние
        print("Первый запуск: сохраняем состояние", is_outage)

    # Сохраняем новое состояние
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({
            "is_outage": is_outage,
            "last_check": datetime.now().isoformat()
        }, f)

if __name__ == "__main__":
    main()

