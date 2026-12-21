"""Generate sample_data/employees.csv — a deliberately dirty fixture dataset (TASK-018).

~200 rows, 8 columns with mixed date formats, trailing whitespace,
case-inconsistent categories, duplicate rows, nulls, and unicode artifacts.

Run:  python scripts/generate_sample_data.py
"""
from __future__ import annotations

import csv
import datetime
import random
import unicodedata
from pathlib import Path

random.seed(42)

FIRST = ["Ava", "Liam", "Noah", "Mia", "Ethan", "Zoe", "Lucas", "Emma", "Omar", "Priya",
         "Chen", "Sofia", "Yuki", "Diego", "Amara", "Igor", "Fatima", "Hugo", "Ines", "Jonas"]
LAST = ["Nguyen", "Smith", "Patel", "Garcia", "Kim", "O'Brien", "Müller", "Rossi", "Silva", "Kowalski",
        "Tanaka", "Dubois", "Ivanov", "Haddad", "Johansson", "Costa", "Weber", "Lopez", "Ali", "Novak"]
DEPARTMENTS = ["Engineering", "engineering", "ENGINEERING", "Sales", "sales", " SALES ", "HR", "Hr", "hr ", "Finance", "finance"]
CITIES = ["New York", "new york", "LONDON", "London", "london", "Tokyo", "tokyo", "Paris", "paris", "Berlin"]
STATUSES = ["active", "Active", "ACTIVE", "inactive", "Inactive", "on leave", "On Leave"]

DATE_FORMATS = [
    lambda d: d.isoformat(),                          # 2024-03-04
    lambda d: f"{d.month:02d}/{d.day:02d}/{d.year}",  # 03/04/2024 (US, ambiguous)
    lambda d: f"{d.day:02d}/{d.month:02d}/{d.year}",  # 04/03/2024 (EU, ambiguous)
    lambda d: d.strftime("%d-%b-%Y"),                 # 04-Mar-2024
    lambda d: d.strftime("%Y%m%d"),                   # 20240304
    lambda d: d.strftime("%B %d, %Y"),                # March 04, 2024
]


def dirty_text(s: str) -> str:
    r = random.random()
    if r < 0.12:
        s = f"  {s}  "
    elif r < 0.18:
        s = f"{s}\t"
    elif r < 0.22:
        s = unicodedata.normalize("NFD", s)  # decomposed accents
    elif r < 0.25:
        s = s.upper()
    return s


def main() -> None:
    rows = []
    for i in range(1, 201):
        emp_id = f"EMP-{i:04d}"
        name = f"{random.choice(FIRST)} {random.choice(LAST)}"
        dept = random.choice(DEPARTMENTS)
        city = random.choice(CITIES)
        salary = random.choice([
            str(random.randint(30_000, 200_000)),
            f"${random.randint(30_000, 200_000):,}",    # currency prefix
            f"{random.randint(30_000, 200_000)} USD",   # unit suffix
            f"{random.randint(30, 200)}k",              # thousands shorthand
            f"{random.randint(30_000, 200_000)}.0",     # float
        ])
        hire = random.choice(DATE_FORMATS)(
            datetime.date(2015 + random.randint(0, 9), random.randint(1, 12), random.randint(1, 28))
        )
        status = random.choice(STATUSES)
        notes = random.choice(["", "top performer", "  remote  ", "contract ends 2025", "na", "N/A", "—"])
        rows.append([emp_id, dirty_text(name), dirty_text(dept), dirty_text(city),
                     salary, hire, dirty_text(status), notes])

    # exact duplicates
    rows += [list(rows[7]), list(rows[42]), list(rows[99]), list(rows[150]), list(rows[180])]

    # nulls (empty cells)
    for _ in range(25):
        rows[random.randrange(len(rows))][random.randrange(1, 8)] = ""

    random.shuffle(rows)

    out = Path(__file__).resolve().parent.parent / "sample_data" / "employees.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["employee_id", "full_name", "department", "city", "salary", "hire_date", "status", "notes"])
        w.writerows(rows)
    print(f"wrote {out} with {len(rows)} rows")


if __name__ == "__main__":
    main()
