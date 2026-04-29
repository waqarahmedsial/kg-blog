import sqlite3
import json

def get_article(article_id: str, db_path: str = "dawn_articles.db") -> dict | None:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    # Main article info
    article = conn.execute("""
        SELECT article_id, order_no, url, title, excerpt, image_url, published_at, scraped_at
        FROM articles
        WHERE article_id = ?
    """, (article_id,)).fetchone()

    if not article:
        conn.close()
        return None

    # Full content blocks
    blocks = conn.execute("""
        SELECT html_tag, content
        FROM article_detail
        WHERE article_id = ?
        ORDER BY id ASC
    """, (article_id,)).fetchall()

    conn.close()

    return {
        "article_id":     article["article_id"],
        "order_no":       article["order_no"],
        "url":            article["url"],
        "title":          article["title"],
        "excerpt":        article["excerpt"],
        "image_url":      article["image_url"],
        "published_at":   article["published_at"],
        "scraped_at":     article["scraped_at"],
        "content":        [{"tag": b["html_tag"], "text": b["content"]} for b in blocks],
    }


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("article_id", help="Article ID to fetch e.g. 335430")
    parser.add_argument("--db", default="dawn_articles.db")
    args = parser.parse_args()

    result = get_article(article_id=args.article_id, db_path=args.db)

    if result:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"Article '{args.article_id}' not found in DB.")