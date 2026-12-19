```python
"""
Core logic for Rokto Setu: blood donor finder for Bangladesh.
"""

import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from werkzeug.security import generate_password_hash, check_password_hash

DB_PATH = Path(__file__).with_name("donors.db")

BLOOD_GROUPS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]

# Recipient group -> donor groups that can safely give to them.
CAN_RECEIVE_FROM = {
    "A+": ["A+", "A-", "O+", "O-"],
    "A-": ["A-", "O-"],
    "B+": ["B+", "B-", "O+", "O-"],
    "B-": ["B-", "O-"],
    "AB+": ["AB+", "AB-", "A+", "A-", "B+", "B-", "O+", "O-"],
    "AB-": ["AB-", "A-", "B-", "O-"],
    "O+": ["O+", "O-"],
    "O-": ["O-"],
}

MIN_DAYS_BETWEEN_DONATIONS = {"Male": 90, "Female": 120}

DIVISIONS = {
    "Dhaka": [
        "Dhaka", "Gazipur", "Narayanganj", "Narsingdi", "Munshiganj",
        "Manikganj", "Kishoreganj", "Tangail", "Faridpur", "Gopalganj",
        "Madaripur", "Rajbari", "Shariatpur"
    ],
    "Chattogram": [
        "Chattogram", "Cox's Bazar", "Cumilla", "Feni", "Noakhali",
        "Lakshmipur", "Chandpur", "Brahmanbaria", "Khagrachhari",
        "Rangamati", "Bandarban"
    ],
    "Rajshahi": [
        "Rajshahi", "Bogura", "Pabna", "Sirajganj", "Natore",
        "Naogaon", "Chapainawabganj", "Joypurhat"
    ],
    "Khulna": [
        "Khulna", "Jashore", "Satkhira", "Bagerhat", "Kushtia",
        "Chuadanga", "Meherpur", "Magura", "Narail", "Jhenaidah"
    ],
    "Barishal": [
        "Barishal", "Bhola", "Patuakhali", "Pirojpur", "Jhalokati", "Barguna"
    ],
    "Sylhet": [
        "Sylhet", "Moulvibazar", "Habiganj", "Sunamganj"
    ],
    "Rangpur": [
        "Rangpur", "Dinajpur", "Kurigram", "Gaibandha", "Lalmonirhat",
        "Nilphamari", "Thakurgaon", "Panchagarh"
    ],
    "Mymensingh": [
        "Mymensingh", "Jamalpur", "Netrokona", "Sherpur"
    ],
}

DISTRICT_TO_DIVISION = {
    district: division
    for division, districts in DIVISIONS.items()
    for district in districts
}

ALL_DISTRICTS = sorted(DISTRICT_TO_DIVISION)

_PHONE_RE = re.compile(r"^01[3-9]\d{8}$")


# ---------- validation ----------

def normalize_phone(raw: str) -> str:
    """Return an 11-digit Bangladeshi mobile number or raise ValueError."""

    digits = re.sub(r"[\s\-()]", "", raw or "")

    if digits.startswith("+880"):
        digits = "0" + digits[4:]
    elif digits.startswith("880"):
        digits = "0" + digits[3:]

    if not _PHONE_RE.match(digits):
        raise ValueError(
            "Enter a valid Bangladeshi mobile number, e.g. 01712345678."
        )

    return digits


def parse_date(text: str):
    """Parse YYYY-MM-DD or DD/MM/YYYY. Blank means never donated."""

    text = (text or "").strip()

    if not text:
        return None

    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            d = datetime.strptime(text, fmt).date()
        except ValueError:
            continue

        if d > date.today():
            raise ValueError("Last donation date cannot be in the future.")

        return d

    raise ValueError(
        "Use the date format YYYY-MM-DD (e.g. 2026-08-30), or leave blank."
    )


def hash_deletion_password(password):
    """Validate and securely hash a donor's deletion password."""

    password = password or ""

    if len(password) < 8:
        raise ValueError(
            "Your deletion password must be at least 8 characters long."
        )

    return generate_password_hash(password)


# ---------- database ----------

def connect(path=DB_PATH):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS donors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            blood_group TEXT NOT NULL,
            gender TEXT NOT NULL,
            district TEXT NOT NULL,
            phone TEXT NOT NULL UNIQUE,
            last_donation TEXT,
            share_phone INTEGER NOT NULL DEFAULT 0,
            deletion_password_hash TEXT
        )
        """
    )

    columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(donors)")
    }

    if "share_phone" not in columns:
        conn.execute(
            "ALTER TABLE donors ADD COLUMN share_phone INTEGER NOT NULL DEFAULT 0"
        )

    if "deletion_password_hash" not in columns:
        conn.execute(
            "ALTER TABLE donors ADD COLUMN deletion_password_hash TEXT"
        )

    conn.commit()
    return conn


# ---------- donor registration ----------

def add_donor(
    conn,
    name,
    blood_group,
    gender,
    district,
    phone,
    last_donation=None,
    share_phone=False,
    deletion_password=None
):
    name = (name or "").strip()

    if len(name) < 2:
        raise ValueError("Please enter the donor's name.")

    if blood_group not in BLOOD_GROUPS:
        raise ValueError("Choose a blood group.")

    if gender not in MIN_DAYS_BETWEEN_DONATIONS:
        raise ValueError("Choose a gender.")

    if district not in DISTRICT_TO_DIVISION:
        raise ValueError("Choose a district.")

    phone = normalize_phone(phone)

    if isinstance(last_donation, str):
        last_donation = parse_date(last_donation)

    share_phone = 1 if share_phone is True else 0

    password_hash = (
        hash_deletion_password(deletion_password)
        if deletion_password
        else None
    )

    try:
        cur = conn.execute(
            """
            INSERT INTO donors (
                name,
                blood_group,
                gender,
                district,
                phone,
                last_donation,
                share_phone,
                deletion_password_hash
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                blood_group,
                gender,
                district,
                phone,
                last_donation.isoformat() if last_donation else None,
                share_phone,
                password_hash
            )
        )

    except sqlite3.IntegrityError:
        raise ValueError(
            "A donor with this phone number is already registered."
        )

    conn.commit()
    return cur.lastrowid


# ---------- profile deletion ----------

def delete_donor_by_phone_and_password(conn, phone, password):
    """
    Delete a donor only when their registered phone and
    deletion password match.
    """

    phone = normalize_phone(phone)

    row = conn.execute(
        """
        SELECT id, deletion_password_hash
        FROM donors
        WHERE phone = ?
        """,
        (phone,)
    ).fetchone()

    if not row or not row["deletion_password_hash"]:
        return False

    if not check_password_hash(
        row["deletion_password_hash"],
        password or ""
    ):
        return False

    conn.execute(
        "DELETE FROM donors WHERE id = ?",
        (row["id"],)
    )

    conn.commit()
    return True


def delete_donor(conn, donor_id):
    """Administrative deletion by donor ID."""

    conn.execute(
        "DELETE FROM donors WHERE id = ?",
        (donor_id,)
    )
    conn.commit()


# ---------- donation records ----------

def mark_donated(conn, donor_id, when=None):
    conn.execute(
        "UPDATE donors SET last_donation = ? WHERE id = ?",
        ((when or date.today()).isoformat(), donor_id)
    )
    conn.commit()


# ---------- donor lists ----------

def all_donors(conn):
    return [
        dict(row)
        for row in conn.execute("SELECT * FROM donors ORDER BY name")
    ]


# ---------- matching ----------

def days_until_eligible(donor, today=None):
    """Return 0 if eligible now, otherwise the number of days to wait."""

    today = today or date.today()

    if not donor["last_donation"]:
        return 0

    last = date.fromisoformat(donor["last_donation"])

    ready = last + timedelta(
        days=MIN_DAYS_BETWEEN_DONATIONS[donor["gender"]]
    )

    return max(0, (ready - today).days)


def find_donors(
    conn,
    blood_needed,
    district=None,
    exact_only=False,
    include_ineligible=False,
    today=None
):
    """Return matching donors, best first."""

    if blood_needed not in BLOOD_GROUPS:
        raise ValueError("Choose the blood group that is needed.")

    groups = (
        [blood_needed]
        if exact_only
        else CAN_RECEIVE_FROM[blood_needed]
    )

    marks = ",".join("?" * len(groups))

    rows = [
        dict(row)
        for row in conn.execute(
            f"SELECT * FROM donors WHERE blood_group IN ({marks})",
            groups
        )
    ]

    division = DISTRICT_TO_DIVISION.get(district)
    results = []

    for donor in rows:
        wait = days_until_eligible(donor, today)

        if wait > 0 and not include_ineligible:
            continue

        donor["wait_days"] = wait
        donor["same_district"] = (
            bool(district) and donor["district"] == district
        )
        donor["same_division"] = (
            bool(division)
            and DISTRICT_TO_DIVISION[donor["district"]] == division
        )
        donor["exact_match"] = donor["blood_group"] == blood_needed

        results.append(donor)

    def key(donor):
        last = donor["last_donation"] or "0000-00-00"

        return (
            donor["wait_days"] > 0,
            not donor["same_district"],
            not donor["same_division"],
            not donor["exact_match"],
            last
        )

    results.sort(key=key)
    return results


# ---------- demo data ----------

SAMPLE_DONORS = [
    ("Demo Donor 1", "O+", "Male", "Dhaka", "01711000001", "2026-05-01"),
    ("Demo Donor 2", "A+", "Female", "Dhaka", "01811000002", "2026-11-20"),
    ("Demo Donor 3", "B+", "Male", "Chattogram", "01911000003", None),
    ("Demo Donor 4", "O-", "Male", "Sylhet", "01611000004", "2026-03-15"),
    ("Demo Donor 5", "AB+", "Female", "Rajshahi", "01511000005", "2026-06-10"),
    ("Demo Donor 6", "A-", "Male", "Gazipur", "01311000006", "2026-07-02"),
    ("Demo Donor 7", "B-", "Female", "Khulna", "01411000007", None),
    ("Demo Donor 8", "O+", "Female", "Narayanganj", "01722000008", "2026-04-12"),
]


def load_sample_data(conn):
    for name, bg, gender, district, phone, last in SAMPLE_DONORS:
        try:
            add_donor(
                conn,
                name,
                bg,
                gender,
                district,
                phone,
                last
            )
        except ValueError:
            pass
```
