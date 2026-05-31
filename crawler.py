"""
Basic web crawler for Ambriant.

Crawls up to MAX_PAGES pages starting from SEED_URLS, staying within the
same registrable domains as the seeds (configurable). For each page it
extracts:
    - url
    - title
    - description (meta description, falls back to og:description)
    - keywords    (meta keywords, split on commas)
    - text        (visible page text, whitespace-normalized, truncated)
    - icon        (favicon / apple-touch-icon URL)
    - screenshot  (relative path under pics/ if Playwright is available)
    - images      (list of {src, alt} for inline <img> tags)

Results are written to OUTPUT_FILE as a JSON array, suitable for loading
in search.js.

Usage:
    pip install requests beautifulsoup4 playwright
    playwright install chromium
    python crawler.py
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

# --- Config ----------------------------------------------------------------

SEED_URLS = [
    # Major platforms
    "https://www.youtube.com/",
    "https://www.reddit.com/",
    "https://x.com/",
    "https://www.instagram.com/",
    "https://www.facebook.com/",
    "https://www.tiktok.com/",
    "https://www.linkedin.com/",
    "https://www.pinterest.com/",
    "https://www.twitch.tv/",
    "https://www.discord.com/",
    # Dev / tech
    "https://github.com/",
    "https://gitlab.com/",
    "https://news.ycombinator.com/",
    "https://stackoverflow.com/",
    "https://stackexchange.com/",
    "https://devdocs.io/",
    "https://www.python.org/",
    "https://nodejs.org/",
    "https://www.rust-lang.org/",
    "https://go.dev/",
    # Reference
    "https://en.wikipedia.org/wiki/Main_Page",
    "https://www.wikidata.org/",
    "https://www.britannica.com/",
    "https://archive.org/",
    "https://www.gutenberg.org/",
    # News
    "https://www.bbc.com/",
    "https://www.cnn.com/",
    "https://www.theguardian.com/",
    "https://www.reuters.com/",
    "https://apnews.com/",
    "https://www.npr.org/",
    "https://www.aljazeera.com/",
    "https://www.bloomberg.com/",
    "https://www.wsj.com/",
    "https://www.economist.com/",
    # Shopping / commerce
    "https://www.amazon.com/",
    "https://www.etsy.com/",
    "https://www.aliexpress.com/",
    # Entertainment / media
    "https://www.imdb.com/",
    "https://www.rottentomatoes.com/",
    "https://www.spotify.com/",
    "https://www.netflix.com/",
    "https://www.last.fm/",
    # Other
    "https://www.weather.com/",
    "https://www.nationalgeographic.com/",
    "https://www.nature.com/",
    "https://arxiv.org/",
    # More dev / docs
    "https://developer.mozilla.org/",
    "https://docs.python.org/3/",
    "https://www.kernel.org/",
    "https://www.gnu.org/",
    "https://kubernetes.io/",
    "https://docs.docker.com/",
    "https://reactjs.org/",
    "https://vuejs.org/",
    "https://angular.io/",
    "https://svelte.dev/",
    "https://nextjs.org/",
    "https://nuxt.com/",
    "https://www.djangoproject.com/",
    "https://flask.palletsprojects.com/",
    "https://fastapi.tiangolo.com/",
    "https://www.postgresql.org/",
    "https://www.mysql.com/",
    "https://www.sqlite.org/",
    "https://redis.io/",
    "https://www.mongodb.com/",
    "https://typescriptlang.org/",
    "https://www.php.net/",
    "https://www.ruby-lang.org/en/",
    "https://kotlinlang.org/",
    "https://swift.org/",
    "https://dart.dev/",
    "https://elixir-lang.org/",
    "https://www.haskell.org/",
    "https://clojure.org/",
    "https://julialang.org/",
    "https://www.scala-lang.org/",
    # More reference / learning
    "https://simple.wikipedia.org/wiki/Main_Page",
    "https://www.khanacademy.org/",
    "https://ocw.mit.edu/",
    "https://www.coursera.org/",
    "https://www.edx.org/",
    "https://www.duolingo.com/",
    "https://en.wiktionary.org/",
    "https://www.merriam-webster.com/",
    "https://dictionary.cambridge.org/",
    "https://www.thesaurus.com/",
    # More news
    "https://www.washingtonpost.com/",
    "https://www.ft.com/",
    "https://www.cnbc.com/",
    "https://www.theverge.com/",
    "https://techcrunch.com/",
    "https://arstechnica.com/",
    "https://www.wired.com/",
    "https://www.engadget.com/",
    "https://slashdot.org/",
    "https://www.politico.com/",
    "https://www.vox.com/",
    # Science / health
    "https://www.nasa.gov/",
    "https://www.esa.int/",
    "https://www.who.int/",
    "https://www.cdc.gov/",
    "https://www.nih.gov/",
    "https://www.science.org/",
    "https://www.scientificamerican.com/",
    "https://www.smithsonianmag.com/",
    # Government / orgs
    "https://www.usa.gov/",
    "https://www.un.org/en/",
    "https://www.europa.eu/",
    "https://www.gov.uk/",
    # Maps / travel
    "https://www.openstreetmap.org/",
    "https://wikitravel.org/en/Main_Page",
    "https://www.lonelyplanet.com/",
    # Sports
    "https://www.espn.com/",
    "https://www.nba.com/",
    "https://www.nfl.com/",
    "https://www.fifa.com/",
    # Communities / Q&A
    "https://serverfault.com/",
    "https://superuser.com/",
    "https://askubuntu.com/",
    "https://math.stackexchange.com/",
    "https://physics.stackexchange.com/",
    "https://unix.stackexchange.com/",
    "https://gamedev.stackexchange.com/",
    "https://mathoverflow.net/",
    "https://quora.com/",
    "https://medium.com/",
    "https://dev.to/",
    "https://hashnode.com/",
    # Open source
    "https://www.linux.org/",
    "https://ubuntu.com/",
    "https://www.debian.org/",
    "https://archlinux.org/",
    "https://www.fedoraproject.org/",
    "https://www.apache.org/",
    "https://www.mozilla.org/",
    "https://www.blender.org/",
    "https://www.gimp.org/",
    "https://www.libreoffice.org/",
    "https://www.eff.org/",
    "https://www.wikimedia.org/",
    # Tools / SaaS
    "https://www.cloudflare.com/",
    "https://aws.amazon.com/",
    "https://cloud.google.com/",
    "https://azure.microsoft.com/",
    "https://www.digitalocean.com/",
    "https://vercel.com/",
    "https://www.netlify.com/",
]

MAX_PAGES = 10000
MAX_CONCURRENCY = 50           # parallel fetch+screenshot workers
REQUEST_TIMEOUT = 5            # seconds — per-page HTTP cap
ROBOTS_TIMEOUT = 5             # seconds — per-host robots.txt cap
DUMP_EVERY_N_PAGES = 100       # checkpoint so a crash never costs everything
DELAY_BETWEEN_REQUESTS = 0.0   # seconds (concurrency naturally paces things)
MAX_TEXT_CHARS = 5000          # truncate page text for storage
USER_AGENT = "AmbriantBot/0.1 (+https://example.invalid/bot)"
OUTPUT_FILE = "index.json"

# Screenshots
TAKE_SCREENSHOTS = True
SCREENSHOT_DIR = "pics"
SCREENSHOT_VIEWPORT = (1280, 800)
SCREENSHOT_NAV_TIMEOUT_MS = 12000

# Image extraction (for image search)
MAX_IMAGES_PER_PAGE = 12
MIN_IMAGE_DIM = 64             # skip <img width/height smaller than this if declared

# If True, restrict crawl to the same host as each seed. If False, follow
# any HTTP(S) link encountered (will explode quickly — use with care).
SAME_HOST_ONLY = True

# If True, respect each site's robots.txt. Disable only when crawling sites
# you own or have explicit permission to crawl.
RESPECT_ROBOTS = True

# --- Implementation --------------------------------------------------------

SKIP_EXTENSIONS = (
    ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico",
    ".pdf", ".zip", ".tar", ".gz", ".rar", ".7z",
    ".mp3", ".mp4", ".avi", ".mov", ".webm",
    ".css", ".js", ".json", ".xml",
)

session = requests.Session()
session.headers.update({"User-Agent": USER_AGENT})

_robots_cache: dict[str, RobotFileParser | None] = {}
_robots_lock = threading.Lock()


def allowed_by_robots(url: str) -> bool:
    if not RESPECT_ROBOTS:
        return True
    parsed = urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    with _robots_lock:
        cached = base in _robots_cache
        rp = _robots_cache.get(base)
    if not cached:
        # NOTE: RobotFileParser.read() uses urllib without a timeout, which
        # can hang forever on slow hosts. Fetch with requests + timeout
        # and feed the lines to the parser ourselves.
        rp = RobotFileParser()
        rp.set_url(f"{base}/robots.txt")
        try:
            r = session.get(f"{base}/robots.txt", timeout=ROBOTS_TIMEOUT,
                            allow_redirects=True)
            if r.status_code >= 400:
                rp.parse([])  # treat as empty / fully allowed
            else:
                rp.parse(r.text.splitlines())
        except Exception:
            rp = None
        with _robots_lock:
            _robots_cache[base] = rp
    if rp is None:
        return True
    try:
        return rp.can_fetch(USER_AGENT, url)
    except Exception:
        return True


def normalize_url(url: str) -> str:
    url, _ = urldefrag(url)
    return url.strip()


def should_crawl(url: str, allowed_hosts: set[str]) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    if not parsed.netloc:
        return False
    if SAME_HOST_ONLY and parsed.netloc not in allowed_hosts:
        return False
    if parsed.path.lower().endswith(SKIP_EXTENSIONS):
        return False
    return True


def extract_text(soup: BeautifulSoup) -> str:
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    text = soup.get_text(separator=" ")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:MAX_TEXT_CHARS]


def extract_meta(soup: BeautifulSoup, name: str) -> str:
    tag = soup.find("meta", attrs={"name": re.compile(f"^{name}$", re.I)})
    if tag and tag.get("content"):
        return tag["content"].strip()
    tag = soup.find("meta", attrs={"property": re.compile(f"^og:{name}$", re.I)})
    if tag and tag.get("content"):
        return tag["content"].strip()
    return ""


def extract_icon(soup: BeautifulSoup, base_url: str) -> str:
    rel_priorities = (
        "apple-touch-icon",
        "icon",
        "shortcut icon",
        "mask-icon",
    )
    candidates: list[tuple[int, str]] = []
    for link in soup.find_all("link", href=True):
        rels = [r.lower() for r in (link.get("rel") or [])]
        for i, want in enumerate(rel_priorities):
            if want in rels:
                candidates.append((i, urljoin(base_url, link["href"].strip())))
                break
    if candidates:
        candidates.sort(key=lambda c: c[0])
        return candidates[0][1]
    # Fallback to /favicon.ico at the site root.
    parsed = urlparse(base_url)
    return f"{parsed.scheme}://{parsed.netloc}/favicon.ico"


def extract_images(soup: BeautifulSoup, base_url: str) -> list[dict]:
    images: list[dict] = []
    seen_srcs: set[str] = set()
    for img in soup.find_all("img"):
        src = (img.get("src") or img.get("data-src") or "").strip()
        if not src or src.startswith("data:"):
            continue
        try:
            w = int(img.get("width") or 0)
            h = int(img.get("height") or 0)
        except (ValueError, TypeError):
            w = h = 0
        if (w and w < MIN_IMAGE_DIM) or (h and h < MIN_IMAGE_DIM):
            continue
        abs_src = urljoin(base_url, src)
        if abs_src in seen_srcs:
            continue
        seen_srcs.add(abs_src)
        alt = (img.get("alt") or "").strip()
        images.append({"src": abs_src, "alt": alt})
        if len(images) >= MAX_IMAGES_PER_PAGE:
            break
    return images


def parse_page(url: str, html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")

    title = (soup.title.string or "").strip() if soup.title else ""
    description = extract_meta(soup, "description")
    keywords_raw = extract_meta(soup, "keywords")
    keywords = [k.strip() for k in keywords_raw.split(",") if k.strip()]
    text = extract_text(soup)
    icon = extract_icon(soup, url)
    images = extract_images(soup, url)

    links = []
    for a in soup.find_all("a", href=True):
        href = normalize_url(urljoin(url, a["href"]))
        if href:
            links.append(href)

    return {
        "url": url,
        "title": title,
        "description": description,
        "keywords": keywords,
        "text": text,
        "icon": icon,
        "images": images,
        "_links": links,
    }


class ScreenshotTaker:
    """Headless-browser screenshots via Playwright. Falls back to no-op
    if Playwright isn't installed or the browser fails to start."""

    def __init__(self) -> None:
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        os.makedirs(SCREENSHOT_DIR, exist_ok=True)
        if not PLAYWRIGHT_AVAILABLE:
            print("[screenshots] Playwright not installed — skipping screenshots.",
                  file=sys.stderr)
            return
        try:
            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch(headless=True)
            self._context = self._browser.new_context(
                viewport={"width": SCREENSHOT_VIEWPORT[0],
                          "height": SCREENSHOT_VIEWPORT[1]},
                user_agent=USER_AGENT,
            )
            self._page = self._context.new_page()
        except Exception as exc:
            print(f"[screenshots] Failed to start browser: {exc}", file=sys.stderr)
            self.close()

    def _filename_for(self, url: str) -> str:
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
        return f"{digest}.jpg"

    def capture(self, url: str) -> str | None:
        if self._page is None:
            return None
        rel_path = os.path.join(SCREENSHOT_DIR, self._filename_for(url))
        if os.path.exists(rel_path):
            return rel_path
        try:
            self._page.goto(url, timeout=SCREENSHOT_NAV_TIMEOUT_MS,
                            wait_until="domcontentloaded")
            # Brief settle for above-the-fold rendering.
            self._page.wait_for_timeout(500)
            self._page.screenshot(
                path=rel_path,
                type="jpeg",
                quality=70,
                full_page=False,
            )
            return rel_path
        except Exception as exc:
            print(f"[screenshot fail] {url}: {exc}", file=sys.stderr)
            return None

    def close(self) -> None:
        for attr in ("_page", "_context", "_browser"):
            obj = getattr(self, attr, None)
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass
                setattr(self, attr, None)
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None


# Each worker thread gets its own ScreenshotTaker because Playwright's
# sync_api objects are bound to the thread that created them.
_thread_local = threading.local()


def _get_thread_shooter() -> "ScreenshotTaker | None":
    if not TAKE_SCREENSHOTS:
        return None
    shooter = getattr(_thread_local, "shooter", None)
    if shooter is None:
        shooter = ScreenshotTaker()
        _thread_local.shooter = shooter
    return shooter


def _close_thread_shooter() -> None:
    shooter = getattr(_thread_local, "shooter", None)
    if shooter is not None:
        shooter.close()
        _thread_local.shooter = None


def _fetch_one(url: str) -> dict | None:
    """Fetch + parse + screenshot a single URL. Runs in a worker thread."""
    if not allowed_by_robots(url):
        return None
    try:
        resp = session.get(url, timeout=REQUEST_TIMEOUT, allow_redirects=True)
    except requests.RequestException as exc:
        print(f"[skip] {url}: {exc}", file=sys.stderr)
        return None

    if resp.status_code != 200:
        print(f"[skip] {url}: HTTP {resp.status_code}", file=sys.stderr)
        return None

    ctype = resp.headers.get("content-type", "")
    if "html" not in ctype.lower():
        return None

    if "charset" not in ctype.lower():
        resp.encoding = resp.apparent_encoding or "utf-8"

    final_url = normalize_url(resp.url)
    page = parse_page(final_url, resp.text)

    shooter = _get_thread_shooter()
    page["screenshot"] = (shooter.capture(final_url) or "") if shooter else ""
    page["_final_url"] = final_url
    return page


def _dump(results: list[dict]) -> None:
    """Atomically write index.json so a crash mid-dump can't corrupt it."""
    tmp = OUTPUT_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    os.replace(tmp, OUTPUT_FILE)


def crawl(seeds: list[str], max_pages: int) -> list[dict]:
    allowed_hosts = {urlparse(s).netloc for s in seeds}
    queue: deque[str] = deque(normalize_url(s) for s in seeds)
    seen: set[str] = set(queue)
    results: list[dict] = []
    last_dump_at = 0

    # Per-task wall clock — if a worker exceeds this we abandon it and move on
    # so a hung host can't stall the whole crawl forever.
    PER_TASK_TIMEOUT = REQUEST_TIMEOUT + SCREENSHOT_NAV_TIMEOUT_MS / 1000 + 5

    pool = ThreadPoolExecutor(max_workers=MAX_CONCURRENCY)
    try:
        in_flight: dict = {}
        task_started: dict = {}

        def submit_next() -> None:
            while queue and len(in_flight) + len(results) < max_pages \
                    and len(in_flight) < MAX_CONCURRENCY:
                url = queue.popleft()
                if not should_crawl(url, allowed_hosts):
                    continue
                fut = pool.submit(_fetch_one, url)
                in_flight[fut] = url
                task_started[fut] = time.monotonic()

        submit_next()

        while in_flight and len(results) < max_pages:
            # Wait briefly for any future; on timeout, check for stuck tasks.
            done, _ = wait(list(in_flight.keys()),
                           timeout=1.0,
                           return_when=FIRST_COMPLETED)

            if not done:
                # No progress in the last second — abandon any tasks that
                # have exceeded the per-task wall clock. We can't actually
                # kill the thread, but we can drop the future so the rest
                # of the crawl makes progress.
                now = time.monotonic()
                stalled = [f for f, t in task_started.items()
                           if now - t > PER_TASK_TIMEOUT]
                for f in stalled:
                    url = in_flight.pop(f, "?")
                    task_started.pop(f, None)
                    print(f"[abandon] {url}: exceeded {PER_TASK_TIMEOUT:.0f}s",
                          file=sys.stderr)
                if stalled:
                    submit_next()
                continue

            for done_fut in done:
                url = in_flight.pop(done_fut)
                task_started.pop(done_fut, None)
                try:
                    page = done_fut.result()
                except Exception as exc:
                    print(f"[error] {url}: {exc}", file=sys.stderr)
                    page = None

                if page is not None:
                    final_url = page.pop("_final_url")
                    links = page.pop("_links")
                    results.append(page)
                    print(f"[{len(results)}/{max_pages}] {final_url}")
                    for link in links:
                        if link in seen:
                            continue
                        seen.add(link)
                        if should_crawl(link, allowed_hosts):
                            queue.append(link)

            # Periodic checkpoint.
            if len(results) - last_dump_at >= DUMP_EVERY_N_PAGES:
                _dump(results)
                last_dump_at = len(results)
                print(f"[checkpoint] wrote {len(results)} pages")

            submit_next()

    except KeyboardInterrupt:
        print("\n[interrupt] dumping partial results...", file=sys.stderr)
    finally:
        # Best-effort: dump whatever we have so the run isn't wasted.
        try:
            _dump(results)
        except Exception as exc:
            print(f"[dump fail] {exc}", file=sys.stderr)
        # Tear down per-thread Playwright instances. Don't wait long.
        for _ in range(MAX_CONCURRENCY):
            pool.submit(_close_thread_shooter)
        pool.shutdown(wait=False, cancel_futures=True)

    return results


def main() -> None:
    results = crawl(SEED_URLS, MAX_PAGES)
    _dump(results)
    print(f"Wrote {len(results)} pages to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
