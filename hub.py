"""Обёртка над ботом: берёт настройки расширения (ext.json) и записывает отправленное в feed.json.
Запуск: python hub.py news|research|sec|github"""
import hashlib, html, importlib, json, os, re, sys, time
import urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).parent
DIR = ROOT  # папка текущего бота
MODULES = {"news": "main", "research": "bot", "sec": "sec_bot", "github": "bot"}


def load(name, default):
    p = DIR / name
    return json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else default


def save(name, data):
    (DIR / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def keywords_first(text):
    lines = text.split("\n")
    kw = [l for l in lines if l.startswith("🔎 ") and not l.startswith("🔎 Проверка")]
    return "\n".join(kw + [l for l in lines if l not in kw])


def record(text):
    if text.startswith(("⚠️", "📊", "🔎 Проверка")):
        return
    links = re.findall(r'href="([^"]+)"', text)
    plain = html.unescape(re.sub(r"<[^>]+>", "", text))
    links = [html.unescape(u) for u in links] or re.findall(r"https?://\S+", plain)
    if not links:
        return
    lines = [l.strip() for l in plain.split("\n") if l.strip() and not l.strip().startswith("http")]
    kw = []
    if lines and lines[0].startswith("🔎 "):
        kw = lines.pop(0)[2:].split(", ")
    item = {"id": hashlib.sha1((links[0] + plain).encode()).hexdigest()[:16], "kw": kw,
            "title": " · ".join(lines[:3]), "url": links[0], "time": int(time.time() * 1000)}
    save("feed.json", ([item] + load("feed.json", []))[:100])


def is_message(url):
    return "api.telegram.org" in url and url.endswith("/sendMessage")


real_urlopen = urllib.request.urlopen


def urlopen(req, *a, **k):
    url = getattr(req, "full_url", req)
    if not is_message(url):
        return real_urlopen(req, *a, **k)
    raw = req.data.decode()
    body = json.loads(raw) if raw.startswith("{") else dict(urllib.parse.parse_qsl(raw))
    body["text"] = keywords_first(body["text"])
    req.data = json.dumps(body).encode()
    req.add_header("Content-Type", "application/json")
    response = real_urlopen(req, *a, **k)
    record(body["text"])
    return response


def patch_requests():
    try:
        import requests
    except ImportError:
        return  # GitHub-бот работает без requests
    real_post = requests.post

    def post(url, *a, **k):
        if not is_message(url):
            return real_post(url, *a, **k)
        key = "json" if "json" in k else "data"
        k[key] = {**k[key], "text": keywords_first(k[key]["text"])}
        response = real_post(url, *a, **k)
        if response.ok:
            record(k[key]["text"])
        return response

    requests.post = post


def main(name):
    global DIR
    DIR, module = ROOT / name, MODULES[name]
    os.chdir(DIR)
    ext = load("ext.json", {})
    if not ext.get("enabled", True):
        return print("Бот выключен в расширении")
    state = load("hub_state.json", {})
    if time.time() - state.get("last", 0) < ext.get("interval", 0) * 60 - 60:
        return print("Ещё не время по расписанию из расширения")
    if "keywords" in ext:
        save("keywords.json", {"keywords": [k["w"] for k in ext["keywords"]],
                               "mode": ext.get("mode", "only_matches"), "send_if_unreadable": True})
    urllib.request.urlopen = urlopen
    patch_requests()
    sys.path[:0] = [str(DIR), str(ROOT)]
    if name != "github":
        import fulltext
        fulltext.SETTINGS_PATH = DIR / "keywords.json"
    sys.argv = [module + ".py"]
    bot = importlib.import_module(module)
    if hasattr(bot, "SOURCES"):
        save("sources_default.json", load("sources_default.json", bot.SOURCES))
        bot.SOURCES = ext.get("sources", bot.SOURCES)
        bot.DIGEST_THRESHOLD = 10**6  # по одной новости на сообщение
    bot.main()
    save("hub_state.json", {"last": time.time()})


if __name__ == "__main__":
    main(sys.argv[1])
