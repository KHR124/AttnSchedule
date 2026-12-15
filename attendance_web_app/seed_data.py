from app import app
from database import db
from models import Staff


STAFF_DATA = {

    "A": [
        "8561",
        "7016",
        "7361",
        "8758",
        "8596",
        "8777",
        "2756",
        "3625",
        "3664",
        "4616",
        "8562",
        "9212"
    ],

    "B": [
        "5545",
        "8644",
        "8759",
        "6775",
        "8655",
        "8897",
        "745",
        "9236"
    ],

    "C": [
        "961",
        "6176",
        "7212",
        "2882",
        "8762",
        "8614",
        "8557",
        "8954",
        "9216"
    ]

}


FEMALES = {

    "2756",
    "3625",
    "3664",
    "4616",
    "8562",
    "9212"

}


with app.app_context():

    for shift, ids in STAFF_DATA.items():

        for staff_id in ids:
            existing = db.session.get(
                Staff,
                staff_id
            )

            if existing:
                continue

            gender = (
                "F"
                if staff_id in FEMALES
                else "M"
            )

            staff = Staff()
            staff.id = staff_id
            staff.name = f"Staff {staff_id}"
            staff.gender = gender
            staff.shift = shift
            db.session.add(staff)

    db.session.commit()

    print("Seed completed.")
