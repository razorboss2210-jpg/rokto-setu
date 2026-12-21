"""
Core logic for Rokto Setu: blood donor finder for Bangladesh.

No user-interface code lives here, so everything can be tested on its own.
"""

import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from werkzeug.security import generate_password_hash, check_password_hash

DB_PATH = Path(__file__).with_name("donors.db")

BLOOD_GROUPS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]

# Recipient group -> donor groups that can safely give to them (red cell compatibility).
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

# Minimum days between whole-blood donations.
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
            deletion_hash TEXT
        )
        """
    )

    # Migration: safely add newer columns to existing databases.
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(donors)")}

    if "share_phone" not in columns:
        conn.execute(
            "ALTER TABLE donors ADD COLUMN share_phone INTEGER NOT NULL DEFAULT 0"
        )

    if "deletion_hash" not in columns:
        conn.execute("ALTER TABLE donors ADD COLUMN deletion_hash TEXT")

    conn.commit()

    # Reload the sample donors if the database is empty (e.g. after a restart).
    if conn.execute("SELECT COUNT(*) FROM donors").fetchone()[0] == 0:
        load_sample_data(conn)

    return conn


def add_donor(conn, name, blood_group, gender, district, phone,
              last_donation=None, share_phone=False, deletion_password=None):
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

    # Phone sharing is disabled unless the donor explicitly agrees.
    share_phone = 1 if share_phone is True else 0

    try:
        cur = conn.execute(
            """
            INSERT INTO donors (
                name, blood_group, gender, district,
                phone, last_donation, share_phone
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                blood_group,
                gender,
                district,
                phone,
                last_donation.isoformat() if last_donation else None,
                share_phone
            )
        )
    except sqlite3.IntegrityError:
        raise ValueError("A donor with this phone number is already registered.")

    if deletion_password:
        conn.execute(
            "UPDATE donors SET deletion_hash = ? WHERE id = ?",
            (generate_password_hash(deletion_password), cur.lastrowid)
        )

    conn.commit()
    return cur.lastrowid


def delete_donor(conn, donor_id):
    conn.execute("DELETE FROM donors WHERE id = ?", (donor_id,))
    conn.commit()


def delete_donor_by_phone_and_password(conn, phone, password):
    """Delete a profile only if the phone and password both match."""
    row = conn.execute(
        "SELECT id, deletion_hash FROM donors WHERE phone = ?",
        (normalize_phone(phone),)
    ).fetchone()

    if not row or not row["deletion_hash"]:
        return False

    if not check_password_hash(row["deletion_hash"], password):
        return False

    delete_donor(conn, row["id"])
    return True


def mark_donated(conn, donor_id, when=None):
    conn.execute(
        "UPDATE donors SET last_donation = ? WHERE id = ?",
        ((when or date.today()).isoformat(), donor_id)
    )
    conn.commit()


def all_donors(conn):
    return [dict(row) for row in conn.execute("SELECT * FROM donors ORDER BY name")]


# ---------- matching ----------

def days_until_eligible(donor, today=None):
    """Return 0 if eligible now, otherwise the number of days to wait."""
    today = today or date.today()

    if not donor["last_donation"]:
        return 0

    last = date.fromisoformat(donor["last_donation"])
    ready = last + timedelta(days=MIN_DAYS_BETWEEN_DONATIONS[donor["gender"]])

    return max(0, (ready - today).days)


def find_donors(conn, blood_needed, district=None, exact_only=False,
                include_ineligible=False, today=None):
    """Return matching donors, best first."""
    if blood_needed not in BLOOD_GROUPS:
        raise ValueError("Choose the blood group that is needed.")

    groups = [blood_needed] if exact_only else CAN_RECEIVE_FROM[blood_needed]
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
        # Only show donors from the chosen district.
        if district and donor["district"] != district:
            continue

        wait = days_until_eligible(donor, today)

        if wait > 0 and not include_ineligible:
            continue

        donor["wait_days"] = wait
        donor["same_district"] = bool(district) and donor["district"] == district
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

# Fictional donors, for demonstration only.
MALE_NAMES = [
    "Arif Hossain", "Tanvir Ahmed", "Sakib Rahman", "Nayeem Islam",
    "Rafi Chowdhury", "Imran Kabir", "Fahim Sarker", "Mehedi Hasan",
    "Shuvo Das", "Rakib Uddin", "Asif Mahmud", "Sabbir Khan",
    "Jubayer Alam", "Tareq Aziz", "Nafis Iqbal",
]

FEMALE_NAMES = [
    "Nusrat Jahan", "Sadia Afrin", "Tasnim Akter", "Farzana Haque",
    "Mim Sultana", "Sharmin Nahar", "Jannatul Ferdous", "Ritu Saha",
    "Sumaiya Karim", "Anika Tabassum", "Lamia Noor", "Fariha Zaman",
    "Ishrat Binte Ali", "Maliha Rahman", "Puja Roy",
]


def build_sample_donors():
    """30 fictional donors for testing."""
    districts = [group[0] for group in DIVISIONS.values()]
    donors = []

    for i in range(30):
        male = i % 2 == 0
        donors.append((
            (MALE_NAMES if male else FEMALE_NAMES)[i // 2],
            BLOOD_GROUPS[i % 8],
            "Male" if male else "Female",
            districts[(i + i // 8) % 8],
            f"010000000{i + 1:02d}",   # 010 is a dummy prefix
            1 if i % 4 < 2 else 0,     # consent to show number
        ))

    return donors


SAMPLE_DONORS = build_sample_donors()


def load_sample_data(conn):
    conn.executemany(
        """
        INSERT OR IGNORE INTO donors
            (name, blood_group, gender, district, phone, share_phone)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        SAMPLE_DONORS
    )
    conn.commit()
