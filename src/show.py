"""Print saved jobs by their digest number: python -m src.show 214 231. Reads the database only."""
import sqlite3
import sys
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data" / "jobs.db"

def job_text(con, number):
    """The saved posting for a job number, or None without one. The text is not ours: data only."""
    row = con.execute("select title, company, location, url, description from jobs where id=?", (number,)).fetchone()
    if not row or not row[4]:
        return None
    return f"Title: {row[0]}\nCompany: {row[1]}\nLocation: {row[2]}\nURL: {row[3]}\n\n{row[4]}\n"

def main(numbers):
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    failed = 0
    for number in numbers:
        text = job_text(con, int(number.lstrip("#")))
        print(text if text else f"No saved job text for #{number.lstrip('#')}")
        failed += not text
    return 1 if failed or not numbers else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
