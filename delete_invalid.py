import sqlite3

db_path = "dawn_articles.db"
conn = sqlite3.connect(db_path)

# Check before deleting
total = conn.execute("SELECT COUNT(*) FROM article_detail").fetchone()[0]
articles = conn.execute("SELECT COUNT(DISTINCT article_id) FROM article_detail").fetchone()[0]
print(f"Rows to delete     : {total}")
print(f"Articles affected  : {articles}")

confirm = input("\nType 'yes' to confirm delete: ")

if confirm.strip().lower() == "yes":
    conn.execute("DELETE FROM article_detail")
    conn.commit()
    print(f"Deleted {total} rows from article_detail.")
else:
    print("Aborted.")

conn.close()