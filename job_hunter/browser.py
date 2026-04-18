# ============================================================
# JobScoutAI — Shared Selenium Browser Helper
#
# Provides a headless browser for scraping JS-rendered sites
# (Indeed, ZipRecruiter, Upwork) without paying for ScraperAPI.
#
# Fallback chain:
#   1. undetected-chrome (best CAPTCHA avoidance)
#   2. Firefox headless (standard Selenium + anti-fingerprint)
#   3. Regular Chrome (standard Selenium + anti-fingerprint)
#   4. None (all browsers failed — ScraperAPI will be used)
#
# Usage pattern:
#   driver = get_driver()          # create once per scraper run
#   set_active_driver(driver)      # share with all scrapers
#   ...
#   close_driver(driver)           # always in a finally block
#
# Individual scrapers call get_active_driver() to reuse the
# session rather than creating a new browser per keyword.
#
# Entry points: get_driver, get_active_driver, set_active_driver,
#               fetch_page, close_driver, save_debug_html,
#               detect_browsers
# Dependencies: selenium, webdriver-manager, undetected-chromedriver
# ============================================================

import os
import time
import random
from datetime import date

# ── Module-level shared driver ────────────────────────────────
# scraper.py creates one driver and registers it here so all
# scrapers can reuse the same browser session without needing
# a changed function signature.
_active_driver = None


def set_active_driver(driver):
    """Register a driver as the shared active browser for this scraper run."""
    global _active_driver
    _active_driver = driver


def get_active_driver():
    """Return the currently active shared browser driver, or None if not set."""
    return _active_driver


# ── User-Agent rotation pool — real browser strings ──────────
_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
]

# ── Browser preference ────────────────────────────────────────
# Read from env var (set by settings.py / Settings UI).
# Values: "auto" | "undetected" | "firefox" | "chrome" | "scraperapi"
_BROWSER_PREF = os.getenv("SCRAPER_BROWSER", "auto").lower()


def get_driver(preferred=None):
    """Create and return a headless browser driver.

    Fallback chain (unless overridden by preferred / SCRAPER_BROWSER):
        undetected-chrome → Firefox → Chrome → None

    preferred: "undetected", "firefox", "chrome", "scraperapi", or "auto"
    Returns None if no supported browser is available, so callers
    can fall back to ScraperAPI or RSS without crashing.
    """
    if preferred is None:
        pref = os.getenv("SCRAPER_BROWSER", _BROWSER_PREF).lower()
    else:
        pref = preferred.lower()

    if pref == "scraperapi":
        # Caller explicitly wants ScraperAPI only — skip browser entirely
        return None

    # ── Explicit preference ──────────────────────────────────
    if pref == "firefox":
        driver = _create_firefox()
        if driver:
            return driver
        print("  [Browser] Firefox not available — install Firefox + geckodriver.")
        return None

    if pref == "undetected":
        driver = _create_undetected_chrome()
        if driver:
            return driver
        print("  [Browser] undetected-chrome not available — install Chrome + pip install undetected-chromedriver.")
        return None

    if pref == "chrome":
        driver = _create_regular_chrome()
        if driver:
            return driver
        print("  [Browser] Chrome not available — install Chrome + chromedriver.")
        return None

    # ── Auto mode: try all in order ──────────────────────────
    driver = _create_undetected_chrome()
    if driver:
        return driver

    driver = _create_firefox()
    if driver:
        return driver

    driver = _create_regular_chrome()
    if driver:
        return driver

    print("  [Browser] No browser found. Install Chrome (recommended) or Firefox for free scraping.")
    print("  [Browser] Falling back to ScraperAPI if key is configured.")
    return None


# ── undetected-chromedriver (best CAPTCHA avoidance) ─────────

def _create_undetected_chrome(headless=True):
    """Create an undetected Chrome driver with anti-fingerprinting.

    Returns a driver instance or None if Chrome/package is not available.
    """
    try:
        import undetected_chromedriver as uc

        options = uc.ChromeOptions()

        if headless:
            options.add_argument("--headless=new")

        # Realistic window size (not the default 800x600 that screams "bot")
        options.add_argument("--window-size=1920,1080")

        # Language and locale
        options.add_argument("--lang=en-US")
        options.add_argument("--accept-lang=en-US,en;q=0.9")

        # Disable automation indicators
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_argument("--disable-infobars")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--no-sandbox")

        # Random User-Agent
        ua = random.choice(_USER_AGENTS)
        options.add_argument(f"--user-agent={ua}")

        # Disable extensions
        options.add_argument("--disable-extensions")

        # GPU and rendering (helps with headless detection)
        options.add_argument("--disable-gpu")
        options.add_argument("--disable-software-rasterizer")

        driver = uc.Chrome(options=options, version_main=None)
        driver.set_page_load_timeout(30)

        # Additional stealth: override navigator.webdriver
        driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
            "source": """
                Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
                Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
                window.chrome = { runtime: {} };
            """
        })

        print("  [Browser] undetected-chrome started (stealth mode)")
        return driver

    except ImportError:
        print("  [Browser] undetected-chromedriver not installed — skipping")
        return None
    except Exception as e:
        print(f"  [Browser] undetected-chrome failed: {e}")
        return None


# ── Firefox with anti-fingerprinting ─────────────────────────

def _create_firefox(headless=True):
    """Create a Firefox driver with anti-fingerprinting.

    Returns a driver instance or None if Firefox is not available.
    """
    try:
        from selenium import webdriver
        from selenium.webdriver.firefox.service import Service as FirefoxService
        from webdriver_manager.firefox import GeckoDriverManager

        options = webdriver.FirefoxOptions()

        if headless:
            options.add_argument("--headless")

        # Realistic window size
        options.add_argument("--width=1920")
        options.add_argument("--height=1080")

        # Anti-fingerprinting preferences
        options.set_preference("general.useragent.override", random.choice(_USER_AGENTS))
        options.set_preference("dom.webdriver.enabled", False)
        options.set_preference("useAutomationExtension", False)
        options.set_preference("intl.accept_languages", "en-US,en")
        options.set_preference("privacy.trackingprotection.enabled", False)

        options.add_argument("--disable-gpu")
        options.add_argument("--no-sandbox")

        service = FirefoxService(GeckoDriverManager().install())
        driver = webdriver.Firefox(service=service, options=options)
        driver.set_page_load_timeout(30)
        print("  [Browser] Firefox headless started (anti-fingerprint mode)")
        return driver

    except Exception as e:
        print(f"  [Browser] Firefox failed: {e}")
        return None


# ── Regular Chrome with anti-fingerprinting ──────────────────

def _create_regular_chrome(headless=True):
    """Create a standard Chrome driver as last browser fallback.

    Returns a driver instance or None if Chrome is not available.
    """
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service as ChromeService
        from webdriver_manager.chrome import ChromeDriverManager

        options = webdriver.ChromeOptions()

        if headless:
            options.add_argument("--headless=new")

        options.add_argument("--window-size=1920,1080")
        options.add_argument("--lang=en-US")
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_argument("--disable-infobars")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-gpu")
        options.add_argument(f"--user-agent={random.choice(_USER_AGENTS)}")
        options.add_experimental_option("excludeSwitches", ["enable-automation"])
        options.add_experimental_option("useAutomationExtension", False)

        service = ChromeService(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=options)
        driver.set_page_load_timeout(30)

        # Override webdriver flag
        driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
            "source": "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        })

        print("  [Browser] Chrome headless started (anti-fingerprint mode)")
        return driver

    except Exception as e:
        print(f"  [Browser] Chrome failed: {e}")
        return None


# ── Page fetching with human-like delay ──────────────────────

def fetch_page(driver, url, wait_selector=None, wait_seconds=10):
    """Load a URL in the browser and return the full page HTML source.

    If wait_selector is given, blocks until that CSS selector appears in the
    DOM (up to wait_seconds).  Otherwise waits for JS to render.

    Includes a random human-like delay after page load to reduce detection.
    Returns empty string on any failure so callers can detect a bad page load.
    """
    try:
        driver.get(url)

        # Human-like delay after page load (1-3 seconds)
        time.sleep(random.uniform(1.0, 3.0))

        if wait_selector:
            from selenium.webdriver.support.ui import WebDriverWait
            from selenium.webdriver.support import expected_conditions as EC
            from selenium.webdriver.common.by import By
            WebDriverWait(driver, wait_seconds).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, wait_selector))
            )

        return driver.page_source
    except Exception as exc:
        print(f"    [Browser] Page load failed for {url}: {exc}")
        return ""


# ── Cleanup ──────────────────────────────────────────────────

def close_driver(driver):
    """Safely quit the browser.  Silently ignores any errors on close."""
    try:
        if driver:
            driver.quit()
    except Exception:
        pass
    # Clear the shared reference if it points to this driver
    global _active_driver
    if _active_driver is driver:
        _active_driver = None


# ── Debug HTML ───────────────────────────────────────────────

def save_debug_html(html, source_name):
    """Save raw HTML to a debug file when a scraper gets 0 results.

    Writes to data/debug_{source_name}_{today}.html so the file can be
    opened in a browser to inspect the real markup and fix CSS selectors.
    Also auto-deletes debug files older than 3 days to avoid clutter.
    """
    os.makedirs("data", exist_ok=True)
    today_str = date.today().isoformat()
    debug_path = os.path.join("data", f"debug_{source_name}_{today_str}.html")
    try:
        with open(debug_path, "w", encoding="utf-8") as fh:
            fh.write(html)
        print(f"    [Debug] HTML saved to {debug_path} — open in browser to inspect selectors")
    except OSError as exc:
        print(f"    [Debug] Could not save debug HTML: {exc}")

    # Auto-delete debug files older than 3 days
    cutoff = (date.today().toordinal() - 3)
    for fname in os.listdir("data"):
        if not (fname.startswith("debug_") and fname.endswith(".html")):
            continue
        fpath = os.path.join("data", fname)
        try:
            # Parse date from filename: debug_source_YYYY-MM-DD.html
            parts = fname.rstrip(".html").rsplit("_", 1)
            if len(parts) == 2:
                fdate = date.fromisoformat(parts[1])
                if fdate.toordinal() < cutoff:
                    os.remove(fpath)
        except (ValueError, OSError):
            pass


# ── Browser detection for Settings UI ────────────────────────

def detect_browsers():
    """Detect which browsers are available on this system.

    Returns a dict with detection status for each browser option.
    Does NOT leave any browser process running.
    """
    result = {
        "undetected_chrome": False,
        "firefox": False,
        "chrome": False,
    }

    # Check undetected-chromedriver package
    try:
        import undetected_chromedriver  # noqa: F401
        result["undetected_chrome"] = True
    except ImportError:
        pass

    # Check Firefox (launch and quit to confirm it works)
    driver = _create_firefox()
    if driver:
        result["firefox"] = True
        try:
            driver.quit()
        except Exception:
            pass

    # Check Chrome (launch and quit to confirm it works)
    driver = _create_regular_chrome()
    if driver:
        result["chrome"] = True
        try:
            driver.quit()
        except Exception:
            pass

    return result
