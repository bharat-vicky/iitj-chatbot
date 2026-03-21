"""
crawler.py — Fixed IIT Jammu Website Crawler

Fixes applied:
  1. Stopped at 108 → 60+ seed URLs cover every section so queue never empties
  2. Resume support  → saves progress every 25 pages; re-run to continue
  3. Better link extraction from JS menus (also scrapes href from onclick attrs)
  4. Empty-page filter → still enqueues their links even when saving no file
  5. Polite delay with jitter so the server doesn't throttle us

Usage:
  python crawler.py           # start / resume automatically
  python crawler.py --fresh   # ignore previous progress, start over
"""
import os, re, json, time, random, hashlib, logging, requests
from pathlib import Path
from typing import Set, List, Dict, Optional, Tuple
from urllib.parse import urljoin, urlparse, urldefrag
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

# ── Config ─────────────────────────────────────────────────────────
BASE_URL  = os.getenv("TARGET_URL", "https://www.iitjammu.ac.in")
RAW_DIR   = Path(os.getenv("RAW_DATA_DIR", "../data/raw"))
MAX_PAGES = int(os.getenv("MAX_CRAWL_PAGES", "500"))
DELAY     = float(os.getenv("CRAWL_DELAY", "1.2"))   # seconds between requests

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}
session = requests.Session()
session.headers.update(HEADERS)
session.max_redirects = 5

# ── Skip patterns ──────────────────────────────────────────────────
SKIP_RE = re.compile(
    r"(saral\.iitjammu|facebook\.com|twitter\.com|youtube\.com"
    r"|linkedin\.com|instagram\.com|t\.me|whatsapp"
    r"|tel:|mailto:|javascript:|#"
    r"|\.pdf$|\.jpg$|\.jpeg$|\.png$|\.gif$|\.svg$|\.ico$|\.webp$"
    r"|\.zip$|\.rar$|\.tar$|\.gz$"
    r"|\.doc$|\.docx$|\.xls$|\.xlsx$|\.ppt$|\.pptx$"
    r"|\.mp4$|\.avi$|\.mkv$|\.mp3$|\.wav$|\.ogg$"
    r"|/wp-admin|/wp-login|/feed/|/xmlrpc)",
    re.IGNORECASE,
)

# ── 60+ seed URLs — every major section of iitjammu.ac.in ──────────
SEEDS: List[str] = [
    # Home & about
    f"{BASE_URL}/",
    f"{BASE_URL}/about",
    f"{BASE_URL}/about-iitjammu",
    f"{BASE_URL}/administration",
    f"{BASE_URL}/director",
    f"{BASE_URL}/board-of-governors",
    f"{BASE_URL}/senate",
    f"{BASE_URL}/contact",
    f"{BASE_URL}/nirf",
    f"{BASE_URL}/iqac",
    f"{BASE_URL}/annual-report",
    f"{BASE_URL}/rti",
    # Academics
    f"{BASE_URL}/academics",
    f"{BASE_URL}/btechprogramme",
    f"{BASE_URL}/mtechprogramme",
    f"{BASE_URL}/mscprogramme",
    f"{BASE_URL}/phd",
    f"{BASE_URL}/minors",
    f"{BASE_URL}/honours",
    f"{BASE_URL}/academic-calendar",
    f"{BASE_URL}/curriculum",
    f"{BASE_URL}/interdisciplinary-dual-degree",
    # Admissions & fees
    f"{BASE_URL}/admissions",
    f"{BASE_URL}/btech-admissions",
    f"{BASE_URL}/mtech-admissions",
    f"{BASE_URL}/phd-admissions",
    f"{BASE_URL}/msc-admissions",
    f"{BASE_URL}/fee",
    f"{BASE_URL}/fee-structure",
    f"{BASE_URL}/scholarship",
    f"{BASE_URL}/scholarships",
    f"{BASE_URL}/mcm-scholarship",
    # Departments
    f"{BASE_URL}/computer_science_engineering",
    f"{BASE_URL}/electrical_engineering",
    f"{BASE_URL}/mechanical_engineering",
    f"{BASE_URL}/civil_engineering",
    f"{BASE_URL}/chemical_engineering",
    f"{BASE_URL}/mathematics",
    f"{BASE_URL}/physics",
    f"{BASE_URL}/chemistry",
    f"{BASE_URL}/hss",
    f"{BASE_URL}/materials_engineering",
    f"{BASE_URL}/biosciences_bioengineering",
    f"{BASE_URL}/departments",
    # Faculty
    f"{BASE_URL}/faculty",
    f"{BASE_URL}/faculty-list",
    f"{BASE_URL}/adjunct-faculty",
    # Research
    f"{BASE_URL}/research",
    f"{BASE_URL}/research-labs",
    f"{BASE_URL}/sponsored-research",
    f"{BASE_URL}/publications",
    f"{BASE_URL}/patents",
    f"{BASE_URL}/hpc",
    f"{BASE_URL}/cif",
    f"{BASE_URL}/solar-research-lab/",
    f"{BASE_URL}/solar-research-lab/about.html",
    f"{BASE_URL}/solar-research-lab/facilities.html",
    f"{BASE_URL}/solar-research-lab/publications.html",
    f"{BASE_URL}/solar-research-lab/investigators.html",
    f"{BASE_URL}/solar-research-lab/funded-project-details.html",
    # Campus & student life
    f"{BASE_URL}/hostel",
    f"{BASE_URL}/student-activities",
    f"{BASE_URL}/clubs",
    f"{BASE_URL}/sports",
    f"{BASE_URL}/student-gymkhana",
    f"{BASE_URL}/medical",
    f"{BASE_URL}/facilities",
    f"{BASE_URL}/library",
    f"{BASE_URL}/mess",
    f"{BASE_URL}/transport",
    # Placements
    f"{BASE_URL}/placements",
    f"{BASE_URL}/placement-brochure",
    f"{BASE_URL}/internship",
    f"{BASE_URL}/training-placement",
    # Notices / news
    f"{BASE_URL}/notices",
    f"{BASE_URL}/news",
    f"{BASE_URL}/events",
    f"{BASE_URL}/tenders",
    f"{BASE_URL}/recruitment",
    f"{BASE_URL}/jobs",
    # Governance / cells
    f"{BASE_URL}/icc",
    f"{BASE_URL}/sc-st-cell",
    f"{BASE_URL}/grievance",
    f"{BASE_URL}/anti-ragging",
    f"{BASE_URL}/alumni",
]


# ── Helpers ────────────────────────────────────────────────────────

def _same_domain(url: str) -> bool:
    return urlparse(url).netloc in ("", urlparse(BASE_URL).netloc)


def _normalize(href: str, base: str) -> Optional[str]:
    if not href or SKIP_RE.search(href):
        return None
    try:
        url, _ = urldefrag(href.strip())
        abs_url = urljoin(base, url)
        if not abs_url.startswith(("http://", "https://")):
            return None
        if not _same_domain(abs_url):
            return None
        # Normalise trailing slash (keep root slash)
        if abs_url != BASE_URL + "/" and abs_url.endswith("/"):
            abs_url = abs_url.rstrip("/")
        return abs_url
    except Exception:
        return None


def _extract_links(soup: BeautifulSoup, page_url: str) -> List[str]:
    """Extract all navigable links from a page including JS onclick hrefs."""
    seen: Set[str] = set()
    links: List[str] = []

    def _add(href: str):
        n = _normalize(href, page_url)
        if n and n not in seen:
            seen.add(n)
            links.append(n)

    # Standard <a href>
    for a in soup.find_all("a", href=True):
        _add(a["href"])

    # onclick="location.href='...'" or window.location='...'
    for el in soup.find_all(onclick=True):
        for m in re.findall(r"""(?:location\.href|window\.location)\s*=\s*['"]([^'"]+)['"]""",
                            el["onclick"]):
            _add(m)

    # data-href attributes (some CMS themes use this)
    for el in soup.find_all(attrs={"data-href": True}):
        _add(el["data-href"])

    return links


def _html_to_md(soup: BeautifulSoup, url: str) -> str:
    """Strip boilerplate and render main content as Markdown."""
    for tag in soup.find_all(
        ["nav", "footer", "script", "style", "noscript",
         "iframe", "button", "form"]
    ):
        tag.decompose()
    for tag in soup.find_all(class_=re.compile(
        r"(breadcrumb|pagination|social|share|cookie|banner|popup|"
        r"modal|sidebar|topbar|navbar|header|back-to-top|scroll)",
        re.I,
    )):
        tag.decompose()

    h1 = soup.find("h1")
    title_tag = soup.find("title")
    title = (h1 or title_tag or soup.new_tag("x")).get_text(strip=True) or "IIT Jammu"
    lines = [f"# {title}", f"**Source:** {url}", "---"]

    main = (
        soup.find("main")
        or soup.find(id=re.compile(r"(content|main|body)", re.I))
        or soup.find(class_=re.compile(r"(content|main|body|wrapper|page)", re.I))
        or soup.find("article")
        or soup.body
    )
    if not main:
        return "\n".join(lines)

    def _tbl(tbl) -> str:
        rows = tbl.find_all("tr")
        if not rows:
            return ""
        out = []
        for i, row in enumerate(rows):
            cells = row.find_all(["th", "td"])
            out.append("| " + " | ".join(c.get_text(strip=True) for c in cells) + " |")
            if i == 0:
                out.append("| " + " | ".join(["---"] * len(cells)) + " |")
        return "\n".join(out)

    def _node(el) -> str:
        if el.name is None:
            return str(el).strip()
        t = el.name.lower()
        if t in ("h1","h2","h3","h4","h5","h6"):
            return f"\n{'#'*int(t[1])} {el.get_text(strip=True)}\n"
        if t == "p":
            tx = el.get_text(" ", strip=True)
            return f"\n{tx}\n" if tx else ""
        if t in ("ul","ol"):
            items = [f"- {li.get_text(' ', strip=True)}" for li in el.find_all("li", recursive=False)]
            return "\n".join(items) + "\n"
        if t == "table":
            return "\n" + _tbl(el) + "\n"
        if t == "a":
            tx = el.get_text(strip=True)
            href = el.get("href", "")
            return f"[{tx}]({urljoin(url, href)})" if href and tx else tx
        if t in ("strong","b"):
            return f"**{el.get_text(strip=True)}**"
        if t in ("em","i"):
            return f"*{el.get_text(strip=True)}*"
        if t == "br":
            return "\n"
        # containers
        parts = [_node(c) if hasattr(c,"name") else str(c).strip() for c in el.children]
        return "\n".join(filter(None, parts))

    body = _node(main)
    body = re.sub(r"\n{4,}", "\n\n\n", body)
    lines.append(body)
    return "\n".join(lines)


def _file_name(url: str) -> str:
    p = urlparse(url)
    path = (p.netloc + p.path).strip("/").replace("/", "__") or "index"
    if len(path) > 90:
        path = path[:80] + "_" + hashlib.md5(url.encode()).hexdigest()[:8]
    return re.sub(r"[^\w\-_.]", "_", path) + ".md"


def _fetch(url: str) -> Tuple[Optional[str], List[str]]:
    try:
        r = session.get(url, timeout=18, allow_redirects=True)
        r.raise_for_status()
        ct = r.headers.get("content-type", "")
        if "text/html" not in ct:
            return None, []
        soup = BeautifulSoup(r.text, "html.parser")
        links = _extract_links(soup, url)
        md = _html_to_md(soup, url)
        # Only save if page has meaningful content beyond the header lines
        header_overhead = len(f"# \n**Source:** {url}\n---\n")
        if (len(md) - header_overhead) < 100:
            return None, links   # empty page — still return links!
        return md, links
    except requests.exceptions.Timeout:
        logger.warning(f"  Timeout: {url}")
        return None, []
    except requests.exceptions.TooManyRedirects:
        logger.warning(f"  Too many redirects: {url}")
        return None, []
    except Exception as e:
        logger.warning(f"  Error ({type(e).__name__}): {url} — {e}")
        return None, []


PROGRESS_FILE = RAW_DIR / "_progress.json"

def _load_progress() -> Tuple[Set[str], List[str]]:
    if PROGRESS_FILE.exists():
        try:
            data = json.loads(PROGRESS_FILE.read_text(encoding="utf-8"))
            visited = set(data.get("visited", []))
            queue   = data.get("queue", [])
            logger.info(f"  ↩  Resuming: {len(visited)} already visited, {len(queue)} in queue")
            return visited, queue
        except Exception:
            pass
    return set(), list(SEEDS)


def _save_progress(visited: Set[str], queue: List[str]):
    PROGRESS_FILE.write_text(
        json.dumps({"visited": list(visited), "queue": queue[:3000]}, indent=2),
        encoding="utf-8",
    )


def run_crawler(resume: bool = True):
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    if resume:
        visited, queue = _load_progress()
    else:
        visited, queue = set(), list(SEEDS)
        logger.info("  🆕 Fresh crawl (ignoring any saved progress)")

    # Remove seeds already visited from queue
    queue = list(dict.fromkeys([u for u in queue if u not in visited]))

    # Count already-saved pages
    crawled = len([f for f in RAW_DIR.glob("*.md") if not f.name.startswith("_")])
    log: List[Dict] = []

    logger.info(
        f"🕷️  Starting | target={MAX_PAGES} pages | "
        f"in_queue={len(queue)} | already_saved={crawled}"
    )

    while queue and crawled < MAX_PAGES:
        url = queue.pop(0)
        if url in visited or SKIP_RE.search(url):
            continue
        visited.add(url)

        logger.info(f"[{crawled+1}/{MAX_PAGES}] {url}")
        md, links = _fetch(url)

        # Add new discovered links to END of queue
        for lnk in links:
            if lnk not in visited and lnk not in queue:
                queue.append(lnk)

        if md:
            fname = _file_name(url)
            (RAW_DIR / fname).write_text(md, encoding="utf-8")
            crawled += 1
            log.append({"url": url, "file": fname, "status": "ok"})
        else:
            log.append({"url": url, "file": None, "status": "empty"})

        # Save progress every 20 pages
        if len(visited) % 20 == 0:
            _save_progress(visited, queue)

        # Polite delay with ±30% random jitter
        time.sleep(DELAY * (0.7 + random.random() * 0.6))

    _save_progress(visited, queue)
    (RAW_DIR / "_crawl_log.json").write_text(
        json.dumps(log, indent=2, ensure_ascii=False), encoding="utf-8",
    )

    remaining = len([u for u in queue if u not in visited])
    logger.info(f"\n✅ Crawl complete | saved={crawled} | queue_remaining={remaining} | visited={len(visited)}")
    if remaining > 0:
        logger.info("  ▶  Run again to continue from where you left off (resume is automatic).")
    return log


if __name__ == "__main__":
    import sys
    fresh = "--fresh" in sys.argv
    run_crawler(resume=not fresh)
