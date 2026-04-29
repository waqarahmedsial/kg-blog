"""
article-scraper.py  —  Scrapes the full content of each article from Dawn.
                        Extracts title, published_date, author from
                        article.story > div.template__header
                        and h* / p tags from
                        article.story > div.template__main > div > div.story__content

                        Scrapes in batches of 100, pausing 5 minutes between batches
                        to avoid rate limiting.

Usage:
    .venv/bin/python article-scraper.py              # scrape all articles
    .venv/bin/python article-scraper.py --start 100  # resume from order_no 100
    .venv/bin/python article-scraper.py --end 50     # only first 50 articles
    .venv/bin/python article-scraper.py --batch 50   # custom batch size
    .venv/bin/python article-scraper.py --pause 10   # custom pause in minutes
"""

import requests
import sqlite3
import time
import argparse
from bs4 import BeautifulSoup

DB_PATH     = "dawn_articles.db"
DELAY       = 1.5       # seconds between each article request
BATCH_SIZE  = 100       # scrape this many articles then pause
BATCH_PAUSE = 5 * 60    # pause duration in seconds (5 minutes)

HEADERS = {"User-Agent": "Mozilla/5.0 (research scraper; contact: admin@caasgroup.com)"}

ALLOWED_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "p"}


# ── DB setup ──────────────────────────────────────────────────────────────────
def init_detail_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS article_detail (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            article_id     TEXT NOT NULL,
            title          TEXT,
            published_date TEXT,
            author         TEXT,
            html_tag       TEXT NOT NULL,
            content        TEXT NOT NULL,
            FOREIGN KEY (article_id) REFERENCES articles(article_id)
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_detail_article
        ON article_detail(article_id)
    """)
    conn.commit()


def already_scraped(conn, article_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM article_detail WHERE article_id = ? LIMIT 1",
        (article_id,)
    ).fetchone()
    return row is not None


def get_articles(conn, start_order: int, end_order: int | None) -> list[dict]:
    query = """
        SELECT article_id, url, order_no
        FROM   articles
        WHERE  order_no >= ?
    """
    params = [start_order]
    if end_order is not None:
        query += " AND order_no <= ?"
        params.append(end_order)
    query += " ORDER BY order_no ASC"

    conn.row_factory = sqlite3.Row
    rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


# ── Parser ────────────────────────────────────────────────────────────────────
def parse_article(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    result = {
        "title":          None,
        "published_date": None,
        "author":         None,
        "blocks":         [],
    }

    story  = soup.select_one("article.story")
    header = story.select_one("div.template__header") if story else None

    if header:
        h2 = header.select_one("h2")
        if h2:
            result["title"] = h2.get_text(" ", strip=True)

        date_el = header.select_one("span.timestamp--date")
        if date_el:
            result["published_date"] = date_el.get_text(" ", strip=True)

        author_el = header.select_one("span.story__byline a")
        if author_el:
            result["author"] = author_el.get_text(" ", strip=True)

    content_div = None
    main_div = story.select_one("div.template__main") if story else None
    if main_div:
        content_div = main_div.select_one("div.story__content")
    if not content_div:
        content_div = soup.select_one("div.story__content")

    if content_div:
        for tag in content_div.find_all(True):
            if tag.name not in ALLOWED_TAGS:
                continue
            if any(p.name in ALLOWED_TAGS for p in tag.parents
                   if p is not content_div):
                continue
            text = tag.get_text(" ", strip=True)
            if text:
                result["blocks"].append({"html_tag": tag.name, "content": text})

    return result


# ── Save ──────────────────────────────────────────────────────────────────────
def save_detail(conn, article_id: str, parsed: dict):
    rows = [
        {
            "article_id":     article_id,
            "title":          parsed["title"],
            "published_date": parsed["published_date"],
            "author":         parsed["author"],
            "html_tag":       b["html_tag"],
            "content":        b["content"],
        }
        for b in parsed["blocks"]
    ]
    conn.executemany("""
        INSERT INTO article_detail
            (article_id, title, published_date, author, html_tag, content)
        VALUES
            (:article_id, :title, :published_date, :author, :html_tag, :content)
    """, rows)
    conn.commit()


# ── Countdown timer ───────────────────────────────────────────────────────────
def countdown(seconds: int):
    for remaining in range(seconds, 0, -1):
        mins, secs = divmod(remaining, 60)
        print(f"\r  Pausing — {mins:02d}:{secs:02d} remaining...", end="", flush=True)
        time.sleep(1)
    print("\r  Pause complete. Resuming...                    ")


# ── Main ──────────────────────────────────────────────────────────────────────
def scrape_articles(db_path=DB_PATH, start_order=1, end_order=None,
                    batch_size=BATCH_SIZE, batch_pause=BATCH_PAUSE):
    conn = sqlite3.connect(db_path)
    init_detail_table(conn)

    articles = get_articles(conn, start_order, end_order)
    total    = len(articles)
    print(f"Articles to process  : {total}")
    print(f"Batch size           : {batch_size}")
    print(f"Pause between batches: {batch_pause // 60} minutes\n")

    sess = requests.Session()
    sess.headers.update(HEADERS)

    done        = 0
    skipped     = 0
    batch_count = 0   # tracks fetched articles in current batch

    for art in articles:
        article_id = art["article_id"]
        url        = art["url"]
        order_no   = art["order_no"]

        if already_scraped(conn, article_id):
            skipped += 1
            continue

        # ── Batch pause ───────────────────────────────────────────────────────
        if batch_count > 0 and batch_count % batch_size == 0:
            print(f"\n  ── Batch of {batch_size} complete ({done} total scraped) ──")
            countdown(batch_pause)
            batch_count = 0

        success = False
        for attempt in range(1, 4):
            try:
                r = sess.get(url, timeout=20)
                r.raise_for_status()
                parsed = parse_article(r.text)

                if not parsed["blocks"]:
                    print(f"  #{order_no:>4} [{article_id}] — no content blocks found, skipping")
                    break

                save_detail(conn, article_id, parsed)
                done        += 1
                batch_count += 1
                print(
                    f"  #{order_no:>4} [{article_id}]"
                    f" | batch {batch_count:>3}/{batch_size}"
                    f" | {len(parsed['blocks']):>3} blocks"
                    f" | {parsed['published_date'] or 'no date'}"
                    f" | {parsed['author'] or 'no author'}"
                    f" | {(parsed['title'] or '')[:40]}"
                )
                success = True
                break

            except requests.HTTPError as e:
                print(f"  #{order_no} attempt {attempt}: HTTP {e.response.status_code}")
                time.sleep(2 ** attempt)
            except Exception as e:
                print(f"  #{order_no} attempt {attempt}: {e}")
                time.sleep(2 ** attempt)

        if not success and attempt == 3:
            print(f"  !! #{order_no} failed after 3 attempts — continuing.")

        time.sleep(DELAY)

    conn.close()
    print(f"\nDone. {done} scraped, {skipped} skipped (already in DB).")


# ── CLI ───────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Scrape full article content into article_detail")
    parser.add_argument("--start",  type=int,   default=1,          help="Start from order_no (default: 1)")
    parser.add_argument("--end",    type=int,   default=None,       help="Stop at order_no (default: all)")
    parser.add_argument("--db",     type=str,   default=DB_PATH,    help="DB file path")
    parser.add_argument("--batch",  type=int,   default=BATCH_SIZE, help="Articles per batch (default: 100)")
    parser.add_argument("--pause",  type=int,   default=5,          help="Pause between batches in minutes (default: 5)")
    args = parser.parse_args()

    scrape_articles(
        db_path     = args.db,
        start_order = args.start,
        end_order   = args.end,
        batch_size  = args.batch,
        batch_pause = args.pause * 60,
    )