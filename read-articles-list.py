"""
list-articles.py  —  paginated listing of scraped Dawn articles
Usage:
    python3 list-articles.py            # page 1 (latest 20)
    python3 list-articles.py 2          # page 2
    python3 list-articles.py 3 --json   # page 3 as raw JSON
"""

import sqlite3
import json
import math
import sys
import argparse
import os

DB_PATH  = os.path.join(os.path.dirname(__file__), "dawn_articles.db")
PER_PAGE = 20


def fetch_page(page: int, db_path: str = DB_PATH):
    if not os.path.exists(db_path):
        print(f"Error: database not found at {db_path}")
        sys.exit(1)

    page     = max(1, page)
    offset   = (page - 1) * PER_PAGE

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    total       = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    total_pages = max(1, math.ceil(total / PER_PAGE))

    rows = conn.execute("""
        SELECT order_no, article_id, url, title, excerpt, image_url, published_at
        FROM   articles
        ORDER  BY order_no DESC
        LIMIT  ? OFFSET ?
    """, (PER_PAGE, offset)).fetchall()
    conn.close()

    return {
        "articles": [dict(r) for r in rows],
        "pagination": {
            "page":        page,
            "per_page":    PER_PAGE,
            "total":       total,
            "total_pages": total_pages,
            "has_prev":    page > 1,
            "has_next":    page < total_pages,
            "prev_page":   page - 1 if page > 1 else None,
            "next_page":   page + 1 if page < total_pages else None,
        },
    }


def print_pretty(data: dict):
    p = data["pagination"]
    articles = data["articles"]

    # ── header ────────────────────────────────────────────────────────────────
    print()
    print(f"  Khawar Ghumman — Dawn Articles")
    print(f"  Page {p['page']} of {p['total_pages']}  "
          f"({p['total']} total articles, {p['per_page']} per page)")
    print("  " + "─" * 70)

    # ── articles ──────────────────────────────────────────────────────────────
    for art in articles:
        print()
        print(f"  #{art['order_no']:>4}  {art['title']}")
        if art.get("published_at"):
            print(f"         📅  {art['published_at']}")
        if art.get("excerpt"):
            # Wrap excerpt at ~70 chars
            words = art["excerpt"].split()
            line, lines = [], []
            for w in words:
                if sum(len(x)+1 for x in line) + len(w) > 68:
                    lines.append(" ".join(line))
                    line = [w]
                else:
                    line.append(w)
            if line:
                lines.append(" ".join(line))
            for ln in lines:
                print(f"         {ln}")
        print(f"         🔗  {art['url']}")

    # ── pagination footer ─────────────────────────────────────────────────────
    print()
    print("  " + "─" * 70)
    nav = []
    if p["has_prev"]:
        nav.append(f"  ← python3 list-articles.py {p['prev_page']}  (newer)")
    if p["has_next"]:
        nav.append(f"  → python3 list-articles.py {p['next_page']}  (older)")
    if nav:
        print("\n".join(nav))
    print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="List scraped Dawn articles (20 per page)")
    parser.add_argument("page", type=int, nargs="?", default=1, help="Page number (default: 1)")
    parser.add_argument("--db", type=str, default=DB_PATH,       help="Path to SQLite DB")
    args = parser.parse_args()

    data = fetch_page(args.page, db_path=args.db)
    print(json.dumps(data, indent=2, ensure_ascii=False))
