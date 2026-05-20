"""Permission-aware optional browser automation tools."""

from __future__ import annotations

from friday.app_config import settings


async def browser_extract_text(url: str) -> str:
    """Open a page with Playwright and return visible text when enabled."""
    if not settings.browser_automation_enabled:
        return "Browser automation is disabled in config."
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return "Playwright is not installed. Browser automation is unavailable."

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=False)
        page = await browser.new_page()
        await page.goto(url, wait_until="domcontentloaded")
        text = await page.locator("body").inner_text(timeout=5000)
        await browser.close()
        return text[:2000]
