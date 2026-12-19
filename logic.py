"""Core logic for Rokto Setu: blood donor finder for Bangladesh.

No user-interface code lives here, so everything can be tested on its own.
"""
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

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

# Minimum days between whole-blood donations. Adjust after checking your sources
# (e.g. Red Crescent / Sandhani guidance) and record the source in your DPJ.
MIN_DAYS_BETWEEN_DONATIONS = {"Male": 90, "Female": 120}

DIVISIONS = {
    "Dhaka": ["Dhaka", "Gazipur", "Narayanganj", "Narsingdi", "Munshiganj", "Manikganj",
              "Kishoreganj", "Tangail", "Faridpur", "Gopalganj", "Madaripur", "Rajbari",
              "Shariatpur"],
    "Chattogram": ["Chattogram", "Cox's Bazar", "Cumilla", "Feni", "Noakhali", "Lakshmipur",
                   "Chandpur", "Brahmanbaria", "Khagrachhari", "Rangamati", "Bandarban"],
    "Rajshahi": ["Rajshahi", "Bogura", "Pabna", "Sirajganj", "Natore", "Naogaon",
                 "Chapainawabganj", "Joypurhat"],
    "Khulna": ["Khulna", "Jashore", "Satkhira", "Bagerhat", "Kushtia", "Chuadanga",
               "Meherpur", "Magura", "Narail", "Jhenaidah"],
    "Barishal": ["Barishal", "Bhola", "Patuakhali", "Pirojpur", "Jhalokati", "Barguna"],
    "Sylhet": ["Sylhet", "Moulvibazar", "Habiganj", "Sunamganj"],
    "Rangpur": ["Rangpur", "Dinajpur", "Kurigram", "Gaibandha", "Lalmonirhat", "Nilphamari",
                "Thakurgaon", "Panchagarh"],
    "Mymensingh": ["Mymensingh", "Jamalpur", "Netrokona", "Sherpur"],
}
DISTRICT_TO_DIVISION = {d: div for div, ds in DIVISIONS.items() for d in ds}
ALL_DISTRICTS = sorted(DISTRICT_TO_DIVISION)

_PHONE_RE = re.compile(r"^01[3-9]\d{8}$")


# ---------- validation ----------
def normalize_phone(raw: str) -> str:
    """Return an 11-digit Bangladeshi mobile number (01XXXXXXXXX) or raise ValueError."""
    digits = re.sub(r"[\s\-()]", "", raw or "")
    if digits.startswith("+880"):
        digits = "0" + digits[4:]
    elif digits.startswith("880"):
        digits = "0" + digits[3:]
    if not _PHONE_RE.match(digits):
        raise ValueError("Enter a valid Bangladeshi mobile number, e.g. 01712345678.")
    return digits


def parse_date(text: str):
    """Parse YYYY-MM-DD (or DD/MM/YYYY). Blank means never donated -> None."""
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
    raise ValueError("Use the date format YYYY-MM-DD (e.g. 2026-08-30), or leave blank.")


# ---------- database ----------
def connect(path=DB_PATH):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS donors (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               name TEXT NOT NULL,
               blood_group TEXT NOT NULL,
               gender TEXT NOT NULL,
               district TEXT NOT NULL,
               phone TEXT NOT NULL UNIQUE,
               last_donation TEXT
           )"""
    )
    return conn


def add_donor(conn, name, blood_group, gender, district, phone, last_donation=None):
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
    try:
        cur = conn.execute(
            "INSERT INTO donors (name, blood_group, gender, district, phone, last_donation)"
            " VALUES (?,?,?,?,?,?)",
            (name, blood_group, gender, district, phone,
             last_donation.isoformat() if last_donation else None),
        )
    except sqlite3.IntegrityError:
        raise ValueError("A donor with this phone number is already registered.")
    conn.commit()
    return cur.lastrowid


def delete_donor(conn, donor_id):
    conn.execute("DELETE FROM donors WHERE id = ?", (donor_id,))
    conn.commit()


def mark_donated(conn, donor_id, when=None):
    conn.execute("UPDATE donors SET last_donation = ? WHERE id = ?",
                 ((when or date.today()).isoformat(), donor_id))
    conn.commit()


def all_donors(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM donors ORDER BY name")]


# ---------- matching ----------
def days_until_eligible(donor, today=None):
    """0 if the donor can give blood now, otherwise the number of days to wait."""
    today = today or date.today()
    if not donor["last_donation"]:
        return 0
    last = date.fromisoformat(donor["last_donation"])
    ready = last + timedelta(days=MIN_DAYS_BETWEEN_DONATIONS[donor["gender"]])
    return max(0, (ready - today).days)


def find_donors(conn, blood_needed, district=None, exact_only=False,
                include_ineligible=False, today=None):
    """Return matching donors, best first.

    Ranking: eligible now > same district > same division > exact blood group
    > longest rest since last donation.
    """
    if blood_needed not in BLOOD_GROUPS:
        raise ValueError("Choose the blood group that is needed.")
    groups = [blood_needed] if exact_only else CAN_RECEIVE_FROM[blood_needed]
    marks = ",".join("?" * len(groups))
    rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM donors WHERE blood_group IN ({marks})", groups)]

    division = DISTRICT_TO_DIVISION.get(district)
    results = []
    for d in rows:
        wait = days_until_eligible(d, today)
        if wait > 0 and not include_ineligible:
            continue
        d["wait_days"] = wait
        d["same_district"] = bool(district) and d["district"] == district
        d["same_division"] = bool(division) and DISTRICT_TO_DIVISION[d["district"]] == division
        d["exact_match"] = d["blood_group"] == blood_needed
        results.append(d)

    def key(d):
        last = d["last_donation"] or "0000-00-00"
        return (d["wait_days"] > 0, not d["same_district"], not d["same_division"],
                not d["exact_match"], last)

    results.sort(key=key)
    return results


# ---------- demo data ----------
SAMPLE_DONORS = [
    # Fictional people and fictional numbers, for demonstration only.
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
    for name, bg, g, dist, phone, last in SAMPLE_DONORS:
        try:
            add_donor(conn, name, bg, g, dist, phone, last)
        except ValueError:
            pass
