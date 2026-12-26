"""Поиск своих ключевых слов в заголовке И в полном тексте статьи.

Настройки лежат в keywords.json рядом с этим файлом:
  keywords            список слов и фраз; пустой список = фильтр выключен
  mode                "only_matches": слать только совпадения
                      "mark": слать всё, совпадения помечать
  send_if_unreadable  слать ли статью, если её текст прочитать не удалось
"""
import html
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

import requests

SETTINGS_PATH = Path(__file__).parent / "keywords.json"
UA = {"User-Agent": "Mozilla/5.0 (compatible; research-alerts-bot)"}
MAX_BYTES = 10_000_000
MIN_TEXT = 500  # меньше: это не статья, а заглушка, капча или страница на JavaScript

SKIP = {"script", "style", "noscript", "nav", "header", "footer", "aside", "form",
        "select", "svg", "template", "ix:header"}
BLOCK = {"p", "div", "li", "br", "tr", "td", "h1", "h2", "h3", "h4", "section"}


def load_settings():
    data = {}
    if SETTINGS_PATH.exists():
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8-sig"))
    mode = data.get("mode", "only_matches")
    if mode not in ("only_matches", "mark"):
        raise ValueError(f"keywords.json: неизвестный mode {mode!r}")
    return {
        "keywords": [k.strip() for k in data.get("keywords", []) if k.strip()],
        "mode": mode,
        "send_if_unreadable": data.get("send_if_unreadable", True),
    }


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = []
        self.all, self.main, self.articles = [], [], []
        self.in_article = self.in_main = 0

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            self.skip.append(tag)
        elif tag == "article":
            if not self.in_article:
                self.articles.append([])
            self.in_article += 1
        elif tag == "main":
            self.in_main += 1
        if tag in BLOCK:
            self.handle_data(" ")

    def handle_endtag(self, tag):
        if tag in SKIP:
            if tag in self.skip:
                del self.skip[len(self.skip) - 1 - self.skip[::-1].index(tag):]
        elif tag == "article" and self.in_article:
            self.in_article -= 1
        elif tag == "main" and self.in_main:
            self.in_main -= 1
        if tag in BLOCK:
            self.handle_data(" ")

    def handle_data(self, data):
        if self.skip:
            return
        self.all.append(data)
        if self.in_main:
            self.main.append(data)
        if self.in_article:
            self.articles[-1].append(data)


def _clean(parts):
    return " ".join("".join(parts).split())


def html_to_text(markup):
    """Текст статьи: самый большой <article>, иначе <main>, иначе вся страница без меню."""
    p = _Text()
    p.feed(markup or "")
    p.close()
    article = max((_clean(a) for a in p.articles), key=len, default="")
    for text in (article, _clean(p.main)):
        if len(text) >= MIN_TEXT:
            return text
    return _clean(p.all)


def fetch_text(url, headers=None):
    """Возвращает текст страницы или None, если прочитать не получилось."""
    try:
        r = requests.get(url, headers=headers or UA, timeout=20, stream=True)
        r.raise_for_status()
        ctype = r.headers.get("content-type", "").lower()
        if ctype and not any(t in ctype for t in ("html", "text", "xml")):
            return None  # PDF, картинка и т.п.
        raw = b""
        for chunk in r.iter_content(65536):
            raw += chunk
            if len(raw) > MAX_BYTES:
                break
        encoding = r.encoding if "charset" in ctype else "utf-8"
        return html_to_text(raw.decode(encoding or "utf-8", errors="replace"))
    except Exception as e:
        print(f"[!] не удалось прочитать {url}: {e}", file=sys.stderr)
        return None


def find_keywords(text, keywords):
    """Целые слова без учёта регистра; множественное число на -s/-es тоже считается."""
    text = " ".join(text.split()).lower()
    found = []
    for kw in keywords:
        phrase = " ".join(kw.split()).lower()
        if re.search(r"(?<!\w)" + re.escape(phrase) + r"(?:s|es)?(?!\w)", text):
            found.append(kw)
    return found


INFO = {}  # ссылка -> (найденные слова, текст) для карточек расширения


def check(settings, title, url, feed_html="", fetch=None):
    """Возвращает (слать_ли, пометка). Пометка пустая, если добавить нечего."""
    keywords = settings["keywords"]
    if not keywords:
        INFO[url] = ([], html_to_text(feed_html))
        return True, ""
    head = f"{title} {html_to_text(feed_html)}"
    body = (fetch or fetch_text)(url)
    found = find_keywords(f"{head} {body or ''}", keywords)
    INFO[url] = (found, body or html_to_text(feed_html))
    if found:
        return True, "🔎 " + ", ".join(found)
    unreadable = body is None or len(body) < MIN_TEXT
    if unreadable and settings["send_if_unreadable"]:
        return True, "⚠️ полный текст не прочитан, проверь вручную"
    return settings["mode"] == "mark", ""
