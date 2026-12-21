from flask import Flask, render_template, request, redirect, url_for, flash
import logic
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static"),
    static_url_path="/static"
)

app.secret_key = os.environ.get("SECRET_KEY", "rokto-setu-development-key")

CENTRES = [
    {"name": "Quantum Blood Lab", "division": "Dhaka",
     "address": "31/V Shilpacharya Zainul Abedin Sarak, Shantinagar, Dhaka 1217"},
    {"name": "Bangladesh Red Crescent Blood Centre", "division": "Dhaka",
     "address": "7/5 Aurangzeb Road, Mohammadpur, Dhaka"},
    {"name": "Sandhani, Dhaka Medical College Unit", "division": "Dhaka",
     "address": "Dhaka Medical College, Dhaka"},
]


def get_connection():
    return logic.connect()


@app.route("/")
def home():
    conn = get_connection()
    try:
        donors = logic.all_donors(conn)
    finally:
        conn.close()
    return render_template("index.html", donors=donors)


@app.route("/find", methods=["GET", "POST"])
def find():
    results = []

    if request.method == "POST":
        blood_needed = request.form.get("blood_group") or None
        district = request.form.get("district") or None

        if blood_needed:
            conn = get_connection()
            try:
                results = logic.find_donors(
                    conn, blood_needed=blood_needed, district=district
                )
            finally:
                conn.close()

    return render_template(
        "find.html",
        results=results,
        blood_groups=logic.BLOOD_GROUPS,
        divisions=logic.DIVISIONS
    )


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        try:
            conn = get_connection()
            try:
                logic.add_donor(
                    conn,
                    name=request.form["name"],
                    phone=request.form["phone"],
                    blood_group=request.form["blood_group"],
                    gender=request.form["gender"],
                    district=request.form["district"],
                    last_donation=request.form.get("last_donation") or None,
                    share_phone=request.form.get("share_phone") == "yes",
                    deletion_password=request.form.get("deletion_password")
                )
            finally:
                conn.close()

            flash("Your donor registration was successful!", "success")
            return redirect(url_for("home"))

        except Exception as error:
            flash(f"Registration failed: {error}", "danger")

    return render_template(
        "register.html",
        blood_groups=logic.BLOOD_GROUPS,
        divisions=logic.DIVISIONS
    )


@app.route("/delete-profile", methods=["GET", "POST"])
def delete_profile():
    if request.method == "POST":
        phone = request.form.get("phone", "")
        password = request.form.get("deletion_password", "")
        conn = get_connection()

        try:
            deleted = logic.delete_donor_by_phone_and_password(
                conn, phone, password
            )
        except ValueError:
            deleted = False
        finally:
            conn.close()

        if deleted:
            flash("Your donor profile has been permanently deleted.", "success")
            return redirect(url_for("home"))

        flash("The details could not be verified. Please check your information.",
              "danger")

    return render_template("delete.html")


@app.route("/donors")
def donors():
    conn = get_connection()
    try:
        all_donors = logic.all_donors(conn)
    finally:
        conn.close()

    # Add each donor's division so the division filter can match it.
    for donor in all_donors:
        donor["division"] = logic.DISTRICT_TO_DIVISION.get(donor["district"])
        donor.pop("deletion_hash", None)  # never send this to the page

    return render_template(
        "donors.html",
        donors=all_donors,
        blood_groups=logic.BLOOD_GROUPS,
        divisions=logic.DIVISIONS
    )


@app.route("/centres")
def centres():
    return render_template("centres.html", centres=CENTRES)


if __name__ == "__main__":
    app.run(debug=True, port=5001)
