"""
indexer.py — Fixed PageIndex Tree Builder for IIT Jammu

Fixes applied:
  1. Gemini 429 rate-limit errors → smart offline summarizer is the DEFAULT.
     Gemini is OPTIONAL (set INDEX_USE_GEMINI_SUMMARIES=true in .env).
  2. When Gemini IS enabled it respects free-tier limits:
       - 5 req/min  → waits the retry-delay returned in the error
       - 1500 req/day → stops and warns when daily budget exhausted
  3. Offline summarizer extracts key sentences using TF-IDF-style scoring
     (no external libraries needed) — works better than first-sentence.
  4. Deduplicates content across files before building the tree.

Usage:
  python indexer.py                        # offline mode (instant, no API)
  INDEX_USE_GEMINI_SUMMARIES=true python indexer.py  # Gemini summaries (slow)
"""
import os, re, json, time, logging, hashlib
from pathlib import Path
from typing import List, Dict, Optional
from datetime import datetime
from collections import Counter
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

RAW_DIR        = Path(os.getenv("RAW_DATA_DIR",       "../data/raw"))
OUT_DIR        = Path(os.getenv("PROCESSED_DATA_DIR", "../data/processed"))
INDEX_FILE     = OUT_DIR / "iitj_index.json"
USE_GEMINI     = os.getenv("INDEX_USE_GEMINI_SUMMARIES", "false").lower() == "true"
GEMINI_MODEL   = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")

# ── Topic taxonomy ─────────────────────────────────────────────────
TAXONOMY: Dict[str, List[str]] = {
    "About IIT Jammu":           ["history","establishment","vision","mission","director","about","profile","overview","introduction","iit jammu","iqac","nirf","annual report"],
    "Academic Programs":         ["btech","b.tech","mtech","m.tech","msc","m.sc","phd","ph.d","programme","program","course","curriculum","degree","undergraduate","postgraduate","doctoral","engineering physics","mathematics computing","minor","honours","dual degree","behavioural"],
    "Admissions":                ["admission","jee","gate","jam","josaa","cutoff","rank","eligibility","apply","application","selection","counselling","seat","category","sc st","obc","ews","quota","merit list","document","offer letter"],
    "Fee Structure":             ["fee","fees","charges","tuition","hostel charges","mess fee","payment","refund","financial","cost","scholarship amount","waiver","caution deposit"],
    "Departments":               ["department","computer science","civil engineering","electrical","mechanical","chemical","mathematics","physics","chemistry","hss","humanities","materials","bioscience","interdisciplinary"],
    "Faculty":                   ["faculty","professor","assistant professor","associate professor","faculty list","research interest","publication","staff","phd supervisor","guide"],
    "Research":                  ["research","publication","journal","conference","sponsored","project","innovation","lab","hpc","agastya","saptarshi","patent","cif","instrumentation","funding","serb","dst","csir"],
    "Campus & Facilities":       ["campus","hostel","mess","cafeteria","sports","gym","library","wifi","internet","medical","bank","atm","jagti","paloura","accommodation","facility","infrastructure","canteen","transport","bus"],
    "Placements":                ["placement","recruit","company","package","lpa","salary","internship","hiring","career","job","offer","tnp","ctc","ppo"],
    "Scholarships & Financial Aid": ["scholarship","mcm","merit-cum-means","freeship","financial aid","stipend","fellowship","waiver","pmrf","visvesvaraya","inspire"],
    "Contact & Administration":  ["contact","address","phone","email","director","registrar","dean","administration","office","helpdesk","reach","location","how to"],
    "Events & Notices":          ["event","news","notice","circular","announcement","seminar","workshop","conference","convocation","fest","tender","recruitment","job opening"],
    "Research Labs & Centers":   ["solar","vlsi","electric vehicle","sustainable energy","smart structure","ai center","center","centre","laboratory","lab "],
}


# ══════════════════════════════════════════════════════════════════
#  Offline Summarizer  (no API needed)
# ══════════════════════════════════════════════════════════════════

def _clean_text(text: str) -> str:
    """Remove Markdown syntax, leaving plain prose."""
    text = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", text)   # links
    text = re.sub(r"[#*_`|>~]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _sentences(text: str) -> List[str]:
    """Split text into sentences, filtering out junk."""
    raw = re.split(r"(?<=[.!?])\s+", _clean_text(text))
    return [s.strip() for s in raw if len(s.strip()) > 25]


def _word_freq(sentences: List[str]) -> Counter:
    """Simple word frequency (stop-word aware)."""
    STOP = {
        "the","a","an","and","or","of","in","to","is","are","was","were",
        "for","on","at","by","this","that","with","from","it","its","be",
        "as","not","have","has","had","he","she","they","we","you","i",
        "will","can","may","all","also","more","about","but","if","so",
    }
    freq: Counter = Counter()
    for s in sentences:
        words = re.findall(r"\b[a-zA-Z]{3,}\b", s.lower())
        freq.update(w for w in words if w not in STOP)
    return freq


def offline_summarize(title: str, text: str, max_chars: int = 220) -> str:
    """
    Extract the 2 most informative sentences using TF-IDF-style scoring.
    Completely offline, no API required.
    Falls back to first sentence if text is short.
    """
    sents = _sentences(text)
    if not sents:
        return _clean_text(text)[:max_chars]
    if len(sents) <= 2:
        summary = " ".join(sents)
        return summary[:max_chars]

    freq = _word_freq(sents)

    def score(s: str) -> float:
        words = re.findall(r"\b[a-zA-Z]{3,}\b", s.lower())
        if not words:
            return 0.0
        # Boost sentences that contain numbers (fees, seats, dates = factual)
        num_bonus = 0.3 if re.search(r"\d", s) else 0.0
        return sum(freq[w] for w in words) / len(words) + num_bonus

    scored = sorted(enumerate(sents), key=lambda x: score(x[1]), reverse=True)
    # Pick top-2, preserve original order
    top_idx = sorted([scored[0][0], scored[1][0]])
    summary = " ".join(sents[i] for i in top_idx)

    # Truncate cleanly at word boundary
    if len(summary) > max_chars:
        summary = summary[:max_chars].rsplit(" ", 1)[0] + "…"
    return summary


# ══════════════════════════════════════════════════════════════════
#  Optional Gemini Summarizer with rate-limit handling
# ══════════════════════════════════════════════════════════════════

_gemini_calls_today  = 0
_DAILY_LIMIT         = 1450          # stay under free-tier 1500/day
_gemini_minute_calls = 0
_gemini_minute_start = time.time()


def _gemini_available() -> bool:
    return USE_GEMINI and bool(os.getenv("GEMINI_API_KEY")) and _gemini_calls_today < _DAILY_LIMIT


def gemini_summarize(title: str, text: str) -> str:
    """
    Call Gemini for a summary. Handles 429 by waiting the suggested delay.
    Returns offline_summarize() result on any failure.
    """
    global _gemini_calls_today, _gemini_minute_calls, _gemini_minute_start

    if not _gemini_available():
        return offline_summarize(title, text)

    # ── Per-minute rate limiting (free tier: 5 req/min for some models) ──
    now = time.time()
    if now - _gemini_minute_start >= 60:
        _gemini_minute_calls = 0
        _gemini_minute_start = now
    if _gemini_minute_calls >= 4:           # leave 1 slot buffer
        sleep_sec = 62 - (now - _gemini_minute_start)
        logger.info(f"  ⏳ Rate-limit window: sleeping {sleep_sec:.0f}s …")
        time.sleep(max(sleep_sec, 1))
        _gemini_minute_calls = 0
        _gemini_minute_start = time.time()

    try:
        import google.generativeai as genai
        genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
        model = genai.GenerativeModel(GEMINI_MODEL)

        prompt = (
            f"Write a 1–2 sentence factual summary of this IIT Jammu web page section.\n"
            f"Include key specifics: numbers, dates, names, requirements.\n"
            f"Section title: {title}\n"
            f"Content:\n{text[:1200]}\n\n"
            f"Summary (max 150 words):"
        )
        resp = model.generate_content(
            prompt,
            generation_config={"temperature": 0.1, "max_output_tokens": 180},
        )
        _gemini_calls_today  += 1
        _gemini_minute_calls += 1
        return resp.text.strip()

    except Exception as e:
        err_str = str(e)

        # Parse retry delay from error message
        retry_match = re.search(r"retry.*?(\d+)\s*s", err_str, re.IGNORECASE)
        if not retry_match:
            retry_match = re.search(r'"seconds":\s*(\d+)', err_str)
        retry_sec = int(retry_match.group(1)) + 5 if retry_match else 65

        if "429" in err_str or "quota" in err_str.lower() or "rate" in err_str.lower():
            logger.warning(f"  ⚠  Gemini 429 — waiting {retry_sec}s then retrying once …")
            time.sleep(retry_sec)
            _gemini_minute_calls = 0
            _gemini_minute_start = time.time()
            # Single retry
            try:
                import google.generativeai as genai
                resp = genai.GenerativeModel(GEMINI_MODEL).generate_content(
                    prompt,
                    generation_config={"temperature": 0.1, "max_output_tokens": 180},
                )
                _gemini_calls_today  += 1
                _gemini_minute_calls += 1
                return resp.text.strip()
            except Exception:
                pass
        else:
            logger.warning(f"  ⚠  Gemini error for '{title}': {err_str[:120]}")

        return offline_summarize(title, text)


def summarize(title: str, text: str) -> str:
    """Unified entry — Gemini if enabled and available, otherwise offline."""
    if _gemini_available():
        return gemini_summarize(title, text)
    return offline_summarize(title, text)


# ══════════════════════════════════════════════════════════════════
#  File parsing helpers
# ══════════════════════════════════════════════════════════════════

def assign_topic(filename: str, content: str) -> str:
    sample = (filename + " " + content[:1500]).lower()
    scores = {
        topic: sum(sample.count(kw) for kw in kws)
        for topic, kws in TAXONOMY.items()
    }
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "About IIT Jammu"


def extract_sections(content: str) -> List[Dict]:
    """Parse Markdown into heading-delimited sections."""
    sections: List[Dict] = []
    current: Optional[Dict] = None
    buf: List[str] = []

    for line in content.split("\n"):
        m = re.match(r"^(#{1,6})\s+(.+)$", line)
        if m:
            if current is not None:
                current["text"] = "\n".join(buf).strip()
                if len(current["text"]) > 40:
                    sections.append(current)
            current = {"title": m.group(2).strip(), "level": len(m.group(1)), "text": ""}
            buf = []
        else:
            buf.append(line)

    if current and buf:
        current["text"] = "\n".join(buf).strip()
        if len(current["text"]) > 40:
            sections.append(current)
    return sections


def page_title(content: str) -> str:
    for line in content.split("\n")[:10]:
        if line.startswith("# "):
            return line[2:].strip()
    return "IIT Jammu Page"


def content_hash(text: str) -> str:
    return hashlib.md5(text[:500].encode()).hexdigest()


# ══════════════════════════════════════════════════════════════════
#  Tree builder
# ══════════════════════════════════════════════════════════════════

_counter = [0]

def new_id() -> str:
    _counter[0] += 1
    return f"{_counter[0]:04d}"


def build_tree() -> Dict:
    md_files = [f for f in RAW_DIR.glob("*.md") if not f.name.startswith("_")]
    logger.info(f"  Found {len(md_files)} markdown files in {RAW_DIR}")

    # ── Group by topic ──────────────────────────────────────────────
    groups: Dict[str, List[Dict]] = {t: [] for t in TAXONOMY}
    groups["About IIT Jammu"] = groups.get("About IIT Jammu", [])   # ensure exists
    seen_hashes: Set[str] = set()

    for fpath in md_files:
        try:
            content = fpath.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        if len(content.strip()) < 80:
            continue

        # Deduplicate (same first-500-chars fingerprint)
        ch = content_hash(content)
        if ch in seen_hashes:
            continue
        seen_hashes.add(ch)

        topic = assign_topic(fpath.stem, content)
        groups.setdefault(topic, []).append({"filename": fpath.name, "content": content})

    # ── Build nodes ─────────────────────────────────────────────────
    root_nodes = []
    total_files = sum(len(v) for v in groups.values())
    processed   = 0

    for topic, files in groups.items():
        if not files:
            continue
        logger.info(f"  [{processed}/{total_files}] Building section: '{topic}' ({len(files)} files)")

        topic_node: Dict = {
            "node_id": new_id(),
            "title":   topic,
            "summary": "",
            "text":    "",
            "nodes":   [],
        }

        for fdata in files:
            content  = fdata["content"]
            sections = extract_sections(content)
            pt       = page_title(content)
            processed += 1

            if not sections:
                # Flat page → single leaf node
                clean = re.sub(r"\n{3,}", "\n\n", content).strip()[:4000]
                topic_node["nodes"].append({
                    "node_id": new_id(),
                    "title":   pt,
                    "summary": summarize(pt, clean),
                    "text":    clean,
                    "source":  fdata["filename"],
                    "nodes":   [],
                })
                continue

            # Multi-section page → hierarchy
            page_node: Dict = {
                "node_id": new_id(),
                "title":   pt,
                "summary": summarize(pt, sections[0]["text"] if sections else ""),
                "text":    "",
                "source":  fdata["filename"],
                "nodes":   [],
            }

            # Stack-based hierarchy builder
            stack: List[tuple] = []   # (level, node_dict)
            for sec in sections:
                lvl  = sec["level"]
                text = sec["text"][:3000]
                node = {
                    "node_id": new_id(),
                    "title":   sec["title"],
                    "summary": summarize(sec["title"], text),
                    "text":    text,
                    "nodes":   [],
                }
                while stack and stack[-1][0] >= lvl:
                    stack.pop()
                parent = stack[-1][1]["nodes"] if stack else page_node["nodes"]
                parent.append(node)
                stack.append((lvl, node))

            topic_node["nodes"].append(page_node)

        # Topic-level summary
        titles = [n["title"] for n in topic_node["nodes"][:5]]
        topic_node["summary"] = (
            f"IIT Jammu information about {topic}. "
            f"Covers: {', '.join(titles[:3])}."
        )
        root_nodes.append(topic_node)

    tree = {
        "doc_name":        "IIT Jammu Official Website",
        "doc_description": (
            "Complete knowledge base for IIT Jammu (Indian Institute of Technology Jammu) — "
            "programs, admissions, fees, faculty, research, campus, placements, scholarships."
        ),
        "source_url":   BASE_URL if "BASE_URL" in dir() else "https://www.iitjammu.ac.in",
        "last_updated": datetime.now().isoformat()[:10],
        "total_nodes":  _counter[0],
        "structure":    root_nodes,
    }
    return tree


# Need Set import
from typing import Set   # noqa: E402 (re-import at module level for clarity)


def run_indexer():
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    mode = "Gemini (rate-limited)" if USE_GEMINI else "Offline TF-IDF (instant, no API)"
    logger.info("🌲 Starting PageIndex tree builder …")
    logger.info(f"   Raw dir : {RAW_DIR}")
    logger.info(f"   Summary mode: {mode}")
    if not USE_GEMINI:
        logger.info("   💡 To enable Gemini summaries: set INDEX_USE_GEMINI_SUMMARIES=true in .env")

    tree = build_tree()

    INDEX_FILE.write_text(
        json.dumps(tree, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    logger.info(f"\n✅ Index built!")
    logger.info(f"   Total nodes  : {tree['total_nodes']}")
    logger.info(f"   Root sections: {len(tree['structure'])}")
    logger.info(f"   Output       : {INDEX_FILE}")
    return tree


if __name__ == "__main__":
    run_indexer()
