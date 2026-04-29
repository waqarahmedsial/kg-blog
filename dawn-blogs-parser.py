import requests
import sqlite3
import time
import re
import json
from bs4 import BeautifulSoup
from urllib.parse import urljoin

BASE_URL   = "https://www.dawn.com"
AUTHOR_URL = "https://www.dawn.com/authors/313/khawar-ghumman"
TOTAL_PAGES = 100
DELAY = 1.5  # seconds between requests

# Simple research UA — works with Dawn without triggering Cloudflare.
HEADERS = {"User-Agent": "Mozilla/5.0 (research scraper; contact: admin@caasgroup.com)"}

# ── DB setup ──────────────────────────────────────────────────────────────────
def init_db(db_path="dawn_articles.db"):
    conn = sqlite3.connect(db_path)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS articles (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            order_no    INTEGER UNIQUE,          -- 1 = latest article on site
            article_id  TEXT UNIQUE,
            url         TEXT UNIQUE NOT NULL,
            title       TEXT,
            excerpt     TEXT,
            image_url   TEXT,
            published_at TEXT,
            scraped_at  TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    # track scraping progress so we can resume
    conn.execute("""
        CREATE TABLE IF NOT EXISTS scrape_progress (
            key   TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    conn.commit()
    return conn


# ── Parser ────────────────────────────────────────────────────────────────────
def parse_articles(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    results = []

    for story in soup.select("article.story"):

        # --- article_id: use data-id attribute on <article> directly ---
        article_id = story.get("data-id")
        if not article_id:
            continue

        # --- URL: prefer story__link, fall back to any /news/ link ---
        a_tag = story.select_one("a.story__link") or story.select_one('a[href*="/news/"]')
        if not a_tag:
            continue
        url = urljoin(BASE_URL, a_tag["href"])

        # --- Title: text of the story__link anchor (cleanest source) ---
        title = a_tag.get_text(strip=True)

        # --- Image ---
        img = story.select_one("img")
        image_url = (
            img.get("src") or img.get("data-src") or img.get("data-lazy-src")
        ) if img else None

        # --- Excerpt: the .story__excerpt div, but strip the nested date span ---
        excerpt = None
        excerpt_el = story.select_one(".story__excerpt")
        if excerpt_el:
            # Remove the nested .story__time span so it doesn't pollute the text
            for tag in excerpt_el.select(".story__time"):
                tag.decompose()
            excerpt = excerpt_el.get_text(" ", strip=True) or None

        # --- Published date: use title attr of .timestamp--time for clean value ---
        #     e.g. title="22 Oct, 2016 10:36am"
        published_at = None
        ts_span = story.select_one(".timestamp--time")
        if ts_span:
            published_at = ts_span.get("title") or ts_span.get_text(strip=True)

        results.append({
            "article_id":   article_id,
            "url":          url,
            "title":        title,
            "excerpt":      excerpt,
            "image_url":    image_url,
            "published_at": published_at,
        })

    return results


# ── Save ──────────────────────────────────────────────────────────────────────
def save_articles(conn, rows: list[dict]) -> int:
    cursor = conn.executemany("""
        INSERT OR IGNORE INTO articles
            (order_no, article_id, url, title, excerpt, image_url, published_at)
        VALUES
            (:order_no, :article_id, :url, :title, :excerpt, :image_url, :published_at)
    """, rows)
    conn.commit()
    return cursor.rowcount


def get_last_page(conn) -> int:
    row = conn.execute(
        "SELECT value FROM scrape_progress WHERE key='last_page'"
    ).fetchone()
    return int(row[0]) if row else 0


def save_progress(conn, page: int):
    conn.execute("""
        INSERT OR REPLACE INTO scrape_progress (key, value)
        VALUES ('last_page', ?)
    """, (str(page),))
    conn.commit()


# ── Main scrape ───────────────────────────────────────────────────────────────
def get_next_order_no(conn) -> int:
    """Return the next order_no to assign (one more than the current max)."""
    row = conn.execute("SELECT MAX(order_no) FROM articles").fetchone()
    return (row[0] or 0) + 1


def scrape(db_path="dawn_articles.db", start_page=None, end_page=TOTAL_PAGES):
    conn = init_db(db_path)
    sess = requests.Session()
    sess.headers.update(HEADERS)

    # resume from last saved page if not overridden
    resume_from = start_page or (get_last_page(conn) + 1)
    print(f"Starting from page {resume_from} → {end_page}\n")

    total_saved = 0

    # order_no assignment:
    #   • page 1, article 1  → order_no 1  (most recent on site)
    #   • increments for every article across all pages
    # When resuming, continue from the highest order_no already stored.
    next_order = get_next_order_no(conn)

    for page in range(resume_from, end_page + 1):
        url = AUTHOR_URL if page == 1 else f"{AUTHOR_URL}/{page}"
        success = False

        for attempt in range(1, 4):          # 3 retries
            try:
                r = sess.get(url, timeout=20)
                r.raise_for_status()
                articles = parse_articles(r.text)

                if not articles:
                    print(f"  Page {page}: no articles found — check selectors")
                    break

                # Inject order_no in site order (top of page 1 = 1)
                for article in articles:
                    article["order_no"] = next_order
                    next_order += 1

                saved = save_articles(conn, articles)
                total_saved += saved
                save_progress(conn, page)
                print(f"  Page {page:>4}/{end_page}: {len(articles):>2} parsed, "
                      f"{saved:>2} new  (total saved: {total_saved})")
                success = True
                break

            except requests.HTTPError as e:
                print(f"  Page {page} attempt {attempt}: HTTP {e.response.status_code}")
                time.sleep(2 ** attempt)
            except Exception as e:
                print(f"  Page {page} attempt {attempt}: {e}")
                time.sleep(2 ** attempt)

        if not success:
            print(f"  !! Page {page} failed after 3 attempts — stopping. Re-run to resume.")
            break

        time.sleep(DELAY)

    conn.close()
    print(f"\nDone. Total new articles saved: {total_saved}")


# ── Quick list (paginated JSON) ───────────────────────────────────────────────
def list_articles(page=1, per_page=10, db_path="dawn_articles.db"):
    import math
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    page     = max(1, page)
    per_page = max(1, min(per_page, 100))
    offset   = (page - 1) * per_page

    total       = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    total_pages = max(1, math.ceil(total / per_page))

    rows = conn.execute("""
        SELECT order_no, article_id, url, title, excerpt, image_url, published_at, scraped_at
        FROM articles
        ORDER BY order_no ASC
        LIMIT ? OFFSET ?
    """, (per_page, offset)).fetchall()
    conn.close()

    return {
        "data": [dict(r) for r in rows],
        "pagination": {
            "page":        page,
            "per_page":    per_page,
            "total":       total,
            "total_pages": total_pages,
            "has_prev":    page > 1,
            "has_next":    page < total_pages,
        },
    }


# ── CLI ───────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Dawn author scraper")
    sub = parser.add_subparsers(dest="cmd")

    s = sub.add_parser("scrape", help="Scrape author pages into DB")
    s.add_argument("--start", type=int, default=None)
    s.add_argument("--end",   type=int, default=TOTAL_PAGES)
    s.add_argument("--db",    type=str, default="dawn_articles.db")

    l = sub.add_parser("list", help="List articles as paginated JSON")
    l.add_argument("--page",     type=int, default=1)
    l.add_argument("--per-page", type=int, default=10)
    l.add_argument("--db",       type=str, default="dawn_articles.db")

    args = parser.parse_args()

    if args.cmd == "list":
        result = list_articles(page=args.page, per_page=args.per_page, db_path=args.db)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        # Default: run scrape (handles both `python3 scraper.py` and `python3 scraper.py scrape`)
        db   = getattr(args, "db",    "dawn_articles.db")
        start = getattr(args, "start", None)
        end   = getattr(args, "end",   TOTAL_PAGES)
        scrape(db_path=db, start_page=start, end_page=end)
