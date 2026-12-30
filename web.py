"""
Веб-доступ для OTTER через Playwright.

Два режима:
  1. fetch_page(url) — открыть страницу, подождать рендер JS, вернуть текст + скриншот.
  2. search(query)   — прогнать запрос через DuckDuckGo (html-версия), вернуть список ссылок.

Никаких интерактивных сессий, ничего не сохраняется на диск:
браузер поднимается headless, страница читается, браузер закрывается.
"""
from __future__ import annotations

import asyncio
import re
from typing import Optional

MAX_TEXT_CHARS = 8000
MAX_LINKS = 20
NAV_TIMEOUT_MS = 25000


def _clean(text: str) -> str:
    """Схлопывает пробелы и пустые строки, чтобы текст не жрал токены."""
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


async def _fetch_async(url: str, want_shot: bool = False) -> dict:
    from playwright.async_api import async_playwright

    result = {"url": url, "text": "", "title": "", "shot": None, "error": None}
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        ctx = await browser.new_context(
            viewport={"width": 1280, "height": 900},
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/120.0 Safari/537.36"),
        )
        page = await ctx.new_page()
        try:
            await page.goto(url, timeout=NAV_TIMEOUT_MS, wait_until="domcontentloaded")
            # Даём странице дождаться JS-рендера.
            try:
                await page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            result["title"] = await page.title()
            # Прокручиваем вниз — многие сайты (в т.ч. Steam) догружают контент лениво.
            try:
                prev_h = 0
                for _ in range(12):
                    h = await page.evaluate("document.body.scrollHeight")
                    if h == prev_h:
                        break
                    prev_h = h
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    await page.wait_for_timeout(700)
                await page.evaluate("window.scrollTo(0, 0)")
                await page.wait_for_timeout(300)
            except Exception:
                pass
            result["text"] = _clean(await page.inner_text("body"))
            if want_shot:
                png = await page.screenshot(full_page=False, type="jpeg", quality=70)
                import base64
                result["shot"] = "data:image/jpeg;base64," + base64.b64encode(png).decode()
        except Exception as e:
            result["error"] = str(e)
        finally:
            await ctx.close()
            await browser.close()
    return result


async def _search_async(query: str) -> list[dict]:
    from playwright.async_api import async_playwright

    links: list[dict] = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        ctx = await browser.new_context(
            viewport={"width": 1280, "height": 900},
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/120.0 Safari/537.36"),
        )
        page = await ctx.new_page()
        try:
            url = "https://www.bing.com/search?q=" + query.replace(" ", "+")
            await page.goto(url, timeout=NAV_TIMEOUT_MS, wait_until="domcontentloaded")
            try:
                await page.wait_for_load_state("networkidle", timeout=6000)
            except Exception:
                pass
            items = await page.query_selector_all("li.b_algo")
            for item in items[:MAX_LINKS]:
                a = await item.query_selector("h2 a")
                if not a:
                    continue
                href = await a.get_attribute("href")
                title = _clean(await a.inner_text())
                snip = await item.query_selector(".b_caption p, .b_lineclamp4")
                snippet = _clean(await snip.inner_text()) if snip else ""
                links.append({"title": title, "url": href, "snippet": snippet})
        except Exception as e:
            links.append({"title": "ОШИБКА", "url": str(e), "snippet": ""})
        finally:
            await ctx.close()
            await browser.close()
    return links


def _run(coro):
    """Запуск корутины из синхронного кода (в т.ч. из потока, где уже есть event loop)."""
    try:
        return asyncio.run(coro)
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()


def fetch_page(url: str, want_shot: bool = False) -> tuple[str, Optional[str]]:
    """Открывает страницу, возвращает (текст_отчёт, data_url_скриншота_или_None)."""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    res = _run(_fetch_async(url, want_shot=want_shot))
    if res["error"]:
        return f"Ошибка загрузки '{url}': {res['error']}", None

    text = res["text"]
    truncated = len(text) > MAX_TEXT_CHARS
    if truncated:
        text = text[:MAX_TEXT_CHARS] + f"\n... [обрезано, всего было {len(res['text'])} симв.]"

    report = (
        f"URL: {res['url']}\n"
        f"Заголовок: {res['title']}\n"
        f"Текст страницы:\n{text if text else '(пусто — возможно, страница грузится JS и не успела)'}"
    )
    if truncated:
        report += "\n(внимание: текст обрезан — открывай фрагмент по якорю или ищи конкретику)"
    return report, res["shot"]


def search(query: str) -> str:
    """Поиск в DuckDuckGo (html-версия, без JS). Возвращает список ссылок со сниппетами."""
    links = _run(_search_async(query))
    if not links:
        return f"Поиск '{query}' не дал результатов (возможно, DuckDuckGo недоступен)."
    lines = [f"Результаты поиска: «{query}»\n"]
    for i, item in enumerate(links, 1):
        lines.append(f"{i}. {item['title']}\n   {item['url']}\n   {item['snippet']}")
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("usage: web.py fetch <url> | web.py search <query>")
        sys.exit(1)
    cmd = sys.argv[1]
    arg = " ".join(sys.argv[2:])
    if cmd == "fetch":
        report, _ = fetch_page(arg, want_shot=False)
        print(report)
    elif cmd == "search":
        print(search(arg))
