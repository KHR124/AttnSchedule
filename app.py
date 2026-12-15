from pathlib import Path
from calendar import monthrange
from datetime import datetime
import hmac
import re
import secrets
from functools import wraps
from itertools import islice
from flask import (
    Flask, abort, flash, g, redirect, render_template, request,
    send_file, session, url_for
)
from flask import send_from_directory
from werkzeug.security import check_password_hash, generate_password_hash
from sqlalchemy import or_, text
from config import Config
from database import db
from models import (
    DayOffRecord,
    LeaveRecord,
    Location,
    MonthlyDayOffRule,
    Staff,
    TotalLate,
    User,
    UserPermission,
)
from attendance_generator import (
    MAIN_HEADERS,
    count_attendance_rows,
    generate_attendance,
    generate_day_off_schedule_excel,
    iter_attendance_rows,
    load_day_off_records,
    load_staff,
    staff_report_dates,
)

app = Flask(
    __name__,
    template_folder="../templates/templates",
    static_folder="../static/static",
)
Path(app.instance_path).mkdir(parents=True, exist_ok=True)
app.config.from_object(Config)
db.init_app(app)

SECTIONS = {
    "dashboard": "Dashboard",
    "staff": "Staff",
    "location": "Location",
    "late": "Late Minutes",
    "leave": "Leave",
    "day_off": "Set Day Off",
    "Report": "Export Excel / Downloads",
}

# 
def user_can(user, section, permission="view"):
    if user is None or section not in SECTIONS:
        return False
    if user.is_admin:
        return True

    access = UserPermission.query.filter_by(
        user_id=user.id,
        section=section
    ).first()
    if access is None:
        return False
    if permission == "edit":
        return access.can_edit
    return access.can_view or access.can_edit

#   
def requires_access(section, permission="view"):
    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = getattr(g, "current_user", None)
            if user is None:
                return redirect(url_for("login"))
            if not user_can(user, section, permission):
                section_name = str(SECTIONS.get(section, section)).lower()
                if permission == "edit":
                    if section == "staff":
                        message = (
                            "You do not have permission to add, edit, or delete "
                            "staff. Ask an administrator to grant Staff Edit access."
                        )
                    else:
                        message = (
                            f"You do not have permission to edit {section_name}. "
                            f"Ask an administrator to grant {SECTIONS.get(section, section)} "
                            "Edit access."
                        )
                else:
                    message = (
                        f"You do not have permission to view {section_name}. "
                        "Ask an administrator to grant access."
                    )
                return render_template(
                    "no_access.html",
                    message=message
                ), 403
            return view(*args, **kwargs)
        return wrapped
    return decorate


def requires_admin(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = getattr(g, "current_user", None)
        if user is None:
            return redirect(url_for("login"))
        if not user.is_admin:
            return render_template(
                "no_access.html",
                message=(
                    "No permission: administrator access is required to view "
                    "or manage user accounts. Ask an administrator to grant "
                    "the Administrator role."
                )
            ), 403
        return view(*args, **kwargs)
    return wrapped


def landing_url(user):
    endpoints = {
        "dashboard": "dashboard",
        "staff": "staff",
        "location": "location",
        "late": "late",
        "leave": "leave",
        "Report": "generate_page",
    }
    for section, endpoint in endpoints.items():
        if user_can(user, section):
            return url_for(endpoint)
    if user.is_admin:
        return url_for("admin")
    return url_for("no_access")


def pagination_page_numbers(current_page, total_pages):
    if total_pages <= 7:
        return list(range(1, total_pages + 1))

    visible_pages = {1, total_pages}
    visible_pages.update(
        range(
            max(2, current_page - 1),
            min(total_pages, current_page + 1) + 1
        )
    )

    pages = []
    previous_page = 0
    for page_number in sorted(visible_pages):
        if page_number - previous_page > 1:
            pages.append(None)
        pages.append(page_number)
        previous_page = page_number
    return pages


@app.before_request
def load_user_and_check_csrf():
    user_id = session.get("user_id")
    g.current_user = db.session.get(User, user_id) if user_id else None
    if g.current_user is not None and not g.current_user.is_active:
        session.clear()
        g.current_user = None

    if request.method == "POST":
        submitted_token = request.form.get("csrf_token", "")
        session_token = session.get("csrf_token", "")
        if not session_token or not hmac.compare_digest(
            submitted_token,
            session_token
        ):
            flash("Your session expired. Please try again.", "error")
            return redirect(request.path)


@app.context_processor
def template_context():
    def csrf_token():
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_urlsafe(32)
        return session["csrf_token"]

    return {
        "current_user": getattr(g, "current_user", None),
        "has_access": user_can,
        "csrf_token": csrf_token,
        "sections": SECTIONS,
    }


@app.route("/generated/<filename>")
@requires_access("Report")
def generated_file(filename):
    generated_folder = Path(__file__).resolve().parent / "generated"
    return send_from_directory(
        str(generated_folder),
        filename
    )

with app.app_context():
    db.create_all()
    if db.engine.dialect.name == "sqlite":
        with db.engine.begin() as connection:
            staff_columns = {
                row[1]
                for row in connection.execute(
                    text("PRAGMA table_info(staff)")
                ).all()
            }
            if "location_code" not in staff_columns:
                connection.execute(text(
                    "ALTER TABLE staff ADD COLUMN location_code VARCHAR(20)"
                ))

            location_columns = {
                row[1]
                for row in connection.execute(
                    text("PRAGMA table_info(location)")
                ).all()
            }
            if "shifts" not in location_columns:
                connection.execute(text(
                    "ALTER TABLE location ADD COLUMN shifts VARCHAR(20)"
                ))
                if "shift" in location_columns:
                    connection.execute(text(
                        "UPDATE location SET shifts = shift "
                        "WHERE shifts IS NULL"
                    ))
            if "is_active" not in location_columns:
                connection.execute(text(
                    "ALTER TABLE location ADD COLUMN is_active "
                    "BOOLEAN NOT NULL DEFAULT 1"
                ))

            monthly_rule_columns = {
                row[1]
                for row in connection.execute(
                    text("PRAGMA table_info(monthly_day_off_rule)")
                ).all()
            }
            if "start_date" not in monthly_rule_columns:
                connection.execute(text(
                    "ALTER TABLE monthly_day_off_rule ADD COLUMN start_date "
                    "VARCHAR(10)"
                ))
                today = datetime.now().date()
                last_day_of_month = monthrange(today.year, today.month)[1]
                legacy_rules = connection.execute(text(
                    "SELECT id, day_of_month FROM monthly_day_off_rule"
                )).all()
                for rule_id, day_of_month in legacy_rules:
                    if day_of_month and 1 <= day_of_month <= 31:
                        start_date = today.replace(
                            day=min(day_of_month, last_day_of_month)
                        ).isoformat()
                        connection.execute(
                            text(
                                "UPDATE monthly_day_off_rule "
                                "SET start_date = :start_date "
                                "WHERE id = :rule_id"
                            ),
                            {"start_date": start_date, "rule_id": rule_id},
                        )
            if "schedule_order" not in monthly_rule_columns:
                connection.execute(text(
                    "ALTER TABLE monthly_day_off_rule "
                    "ADD COLUMN schedule_order INTEGER"
                ))
    admin_username = app.config.get("ADMIN_USERNAME")
    admin_password = app.config.get("ADMIN_PASSWORD")
    if bool(admin_username) != bool(admin_password):
        raise RuntimeError(
            "Set both ADMIN_USERNAME and ADMIN_PASSWORD to create the "
            "initial administrator."
        )
    if (
        admin_username
        and admin_password
        and User.query.filter_by(is_admin=True).first() is None
    ):
        normalized_username = admin_username.strip().lower()
        if not re.fullmatch(r"[a-z0-9_-]{3,40}", normalized_username):
            raise RuntimeError(
                "ADMIN_USERNAME must be 3-40 characters using letters, "
                "numbers, underscores, or hyphens."
            )
        if len(admin_password) < 10:
            raise RuntimeError(
                "ADMIN_PASSWORD must be at least 10 characters."
            )
        initial_admin = User()
        initial_admin.username = normalized_username
        initial_admin.password_hash = generate_password_hash(admin_password)
        initial_admin.is_admin = True
        initial_admin.is_active = True
        db.session.add(initial_admin)
        db.session.commit()

@app.route("/")
@requires_access("dashboard")
def dashboard():
    total_staff = Staff.query.count()

    shift_a = Staff.query.filter_by(
        shift="A"
    ).count()

    shift_b = Staff.query.filter_by(
        shift="B"
    ).count()

    shift_c = Staff.query.filter_by(
        shift="C"
    ).count()

    return render_template(
        "dashboard.html",
        total_staff=total_staff,
        shift_a=shift_a,
        shift_b=shift_b,
        shift_c=shift_c
    )


@app.route("/staff")
@requires_access("staff")
def staff():
    section = request.args.get("section", "all")
    if section not in {"all", "working", "stopped"}:
        flash("Choose a valid staff section.", "error")
        section = "all"

    search_query = request.args.get("q", "").strip()[:100]
    query = Staff.query.outerjoin(
        Location,
        Staff.location_code == Location.code,
    )
    if section == "working":
        query = query.filter(
            or_(Staff.stop_date.is_(None), Staff.stop_date == "")
        )
    elif section == "stopped":
        query = query.filter(
            Staff.stop_date.isnot(None),
            Staff.stop_date != "",
        )

    if search_query:
        escaped_query = (
            search_query
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        pattern = f"%{escaped_query}%"
        query = query.filter(or_(
            Staff.id.ilike(pattern, escape="\\"),
            Staff.name.ilike(pattern, escape="\\"),
            Staff.location_code.ilike(pattern, escape="\\"),
            Location.code.ilike(pattern, escape="\\"),
            Location.name.ilike(pattern, escape="\\"),
        ))

    start_date_value = request.args.get("start_date", "").strip()
    end_date_value = request.args.get("end_date", "").strip()
    date_filter_column = (
        Staff.stop_date if section == "stopped" else Staff.start_date
    )
    date_error = None
    parsed_start_date = None
    parsed_end_date = None
    try:
        if start_date_value:
            parsed_start_date = datetime.strptime(
                start_date_value, "%Y-%m-%d"
            ).date()
        if end_date_value:
            parsed_end_date = datetime.strptime(
                end_date_value, "%Y-%m-%d"
            ).date()
        if (
            parsed_start_date
            and parsed_end_date
            and parsed_end_date < parsed_start_date
        ):
            date_error = "End date cannot be earlier than start date."
    except ValueError:
        date_error = "Choose valid start and end dates."

    if date_error:
        flash(date_error, "error")
        total_rows = 0
    else:
        if parsed_start_date:
            start_date_value = parsed_start_date.isoformat()
            query = query.filter(or_(
                date_filter_column.is_(None),
                date_filter_column == "",
                date_filter_column >= start_date_value,
            ))
        if parsed_end_date:
            end_date_value = parsed_end_date.isoformat()
            query = query.filter(or_(
                date_filter_column.is_(None),
                date_filter_column == "",
                date_filter_column <= end_date_value,
            ))
        total_rows = query.count()

    page_size_options = list(range(10, 101, 10))
    try:
        page_size = int(request.args.get("per_page", "10"))
    except ValueError:
        page_size = 10
        flash("Choose a valid number of rows per page.", "error")
    if page_size not in page_size_options:
        page_size = 10
        flash("Choose a page size between 10 and 100.", "error")

    try:
        page_number = int(request.args.get("page", "1"))
    except ValueError:
        page_number = 1
        flash("Choose a valid staff page.", "error")
    if page_number < 1:
        page_number = 1
        flash("Choose a valid staff page.", "error")

    total_pages = (total_rows + page_size - 1) // page_size
    if total_pages and page_number > total_pages:
        flash("The requested staff page is out of range.", "error")
        rows = []
    elif date_error:
        rows = []
    else:
        rows = (
            query.order_by(Staff.id)
            .offset((page_number - 1) * page_size)
            .limit(page_size)
            .all()
        )

    if search_query and total_rows == 1 and user_can(
        g.current_user,
        "staff",
        "edit"
    ):
        return redirect(url_for("edit_staff", staff_id=rows[0].id))

    return render_template(
        "staff.html",
        rows=rows,
        section=section,
        search_query=search_query,
        search_performed=bool(search_query),
        start_date_value=start_date_value,
        end_date_value=end_date_value,
        page_size=page_size,
        page_size_options=page_size_options,
        page_number=page_number,
        total_rows=total_rows,
        total_pages=total_pages,
        page_numbers=pagination_page_numbers(page_number, total_pages),
    )


def staff_form_values():
    return {
        "id": request.form.get("id", "").strip(),
        "name": request.form.get("name", "").strip(),
        "gender": request.form.get("gender", "").strip().upper(),
        "shift": request.form.get("shift", "").strip().upper(),
        "start_date": request.form.get("start_date", "").strip(),
        "stop_date": request.form.get("stop_date", "").strip(),
        "location_code": request.form.get("location_code", "").strip(),
    }


def validate_staff_form(values):
    if (
        not values["id"]
        or len(values["id"]) > 20
        or not values["name"]
        or len(values["name"]) > 100
    ):
        return "Staff ID (1-20 characters) and name (1-100 characters) are required."
    if values["gender"] not in {"M", "F"}:
        return "Gender must be M or F."
    if values["shift"] not in {"A", "B", "C"}:
        return "Shift must be A, B, or C."
    if values["location_code"]:
        location = db.session.get(Location, values["location_code"])
        if location is None:
            return "Choose a valid location."
        if not location.is_active:
            return "Choose an active location."
        location_shifts = set(location.shifts.split(",")) if location.shifts else set()
        if values["shift"] not in location_shifts:
            return "The selected staff shift is not enabled for this location."

    try:
        start_date = (
            datetime.strptime(values["start_date"], "%Y-%m-%d").date()
            if values["start_date"] else None
        )
        stop_date = (
            datetime.strptime(values["stop_date"], "%Y-%m-%d").date()
            if values["stop_date"] else None
        )
    except ValueError:
        return "Enter valid start and stop dates."

    if start_date and stop_date and stop_date < start_date:
        return "Stop date cannot be earlier than start date."
    return None


@app.route("/staff/add", methods=["GET", "POST"])
@requires_access("staff", "edit")
def add_staff():
    if request.method == "GET":
        return render_template(
            "staff_detail.html",
            row=None,
            form_data={},
            is_new=True,
            locations=Location.query.filter_by(is_active=True).order_by(
                Location.code
            ).all(),
        )

    values = staff_form_values()
    error = validate_staff_form(values)
    if error:
        flash(error, "error")
        return render_template(
            "staff_detail.html",
            row=None,
            form_data=values,
            is_new=True,
            locations=Location.query.filter_by(is_active=True).order_by(
                Location.code
            ).all(),
        ), 400
    if db.session.get(Staff, values["id"]):
        flash("Staff ID already exists.", "error")
        return render_template(
            "staff_detail.html",
            row=None,
            form_data=values,
            is_new=True,
            locations=Location.query.filter_by(is_active=True).order_by(
                Location.code
            ).all(),
        ), 400

    row = Staff()
    row.id = values["id"]
    row.name = values["name"]
    row.gender = values["gender"]
    row.shift = values["shift"]
    row.start_date = values["start_date"] or None
    row.stop_date = values["stop_date"] or None
    row.location_code = values["location_code"] or None
    db.session.add(row)
    db.session.commit()
    flash("Staff added successfully.", "success")
    return redirect(url_for("staff"))


@app.route("/staff/delete/<staff_id>", methods=["POST"])
@requires_access("staff", "edit")
def delete_staff(staff_id):
    row = db.session.get(
        Staff,
        staff_id
    )

    if row:
        DayOffRecord.query.filter_by(staff_id=staff_id).delete(
            synchronize_session=False
        )
        MonthlyDayOffRule.query.filter_by(staff_id=staff_id).delete(
            synchronize_session=False
        )
        db.session.delete(row)
        db.session.commit()

    return redirect("/staff")


@app.route("/staff/<staff_id>/edit", methods=["GET", "POST"])
@requires_access("staff", "edit")
def edit_staff(staff_id):
    row = db.session.get(Staff, staff_id)
    if row is None:
        abort(404)

    if request.method == "POST":
        values = staff_form_values()
        error = validate_staff_form(values)
        if error:
            flash(error, "error")
            return render_template(
                "staff_detail.html",
                row=row,
                form_data=values,
                locations=Location.query.filter_by(is_active=True).order_by(
                    Location.code
                ).all(),
            ), 400

        existing = db.session.get(Staff, values["id"])
        if existing is not None and existing.id != row.id:
            flash("That Staff ID already exists.", "error")
            return render_template(
                "staff_detail.html",
                row=row,
                form_data=values,
                locations=Location.query.filter_by(is_active=True).order_by(
                    Location.code
                ).all(),
            ), 400

        old_id = row.id
        row.id = values["id"]
        row.name = values["name"]
        row.gender = values["gender"]
        row.shift = values["shift"]
        row.start_date = values["start_date"] or None
        row.stop_date = values["stop_date"] or None
        row.location_code = values["location_code"] or None

        if values["id"] != old_id:
            TotalLate.query.filter_by(staff_id=old_id).update(
                {TotalLate.staff_id: values["id"]},
                synchronize_session=False
            )
            LeaveRecord.query.filter_by(staff_id=old_id).update(
                {LeaveRecord.staff_id: values["id"]},
                synchronize_session=False
            )
            DayOffRecord.query.filter_by(staff_id=old_id).update(
                {DayOffRecord.staff_id: values["id"]},
                synchronize_session=False
            )
            MonthlyDayOffRule.query.filter_by(staff_id=old_id).update(
                {MonthlyDayOffRule.staff_id: values["id"]},
                synchronize_session=False
            )

        db.session.commit()
        flash("Staff details updated successfully.", "success")
        return redirect(url_for("staff"))

    return render_template(
        "staff_detail.html",
        row=row,
        form_data={},
        is_new=False,
        locations=Location.query.filter_by(is_active=True).order_by(
            Location.code
        ).all(),
    )


@app.route("/location")
@requires_access("location")
def location():
    section = request.args.get("section", "active")
    if section not in {"active", "deactivated"}:
        flash("Choose a valid location section.", "error")
        section = "active"

    search_query = request.args.get("q", "").strip()[:100]
    query = Location.query.filter_by(is_active=(section == "active"))
    if search_query:
        escaped_query = (
            search_query
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        pattern = f"%{escaped_query}%"
        query = query.filter(or_(
            Location.code.ilike(pattern, escape="\\"),
            Location.name.ilike(pattern, escape="\\"),
        ))

    page_size_options = list(range(10, 101, 10))
    try:
        page_size = int(request.args.get("per_page", "10"))
    except ValueError:
        page_size = 10
        flash("Choose a valid number of rows per page.", "error")
    if page_size not in page_size_options:
        page_size = 10

    try:
        page_number = int(request.args.get("page", "1"))
    except ValueError:
        page_number = 1
    if page_number < 1:
        page_number = 1

    total_rows = query.count()
    total_pages = (total_rows + page_size - 1) // page_size
    if total_pages and page_number > total_pages:
        rows = []
    else:
        rows = (
            query.order_by(Location.code)
            .offset((page_number - 1) * page_size)
            .limit(page_size)
            .all()
        )

    return render_template(
        "location.html",
        rows=rows,
        section=section,
        search_query=search_query,
        search_performed=bool(search_query),
        page_size=page_size,
        page_size_options=page_size_options,
        page_number=page_number,
        total_rows=total_rows,
        total_pages=total_pages,
        page_numbers=pagination_page_numbers(page_number, total_pages),
    )


@app.route("/location/<location_code>")
@requires_access("location")
def view_location(location_code):
    row = db.session.get(Location, location_code)
    if row is None:
        abort(404)

    staff_by_shift = {shift: [] for shift in ("A", "B", "C")}
    assigned_staff = (
        Staff.query
        .filter_by(location_code=row.code)
        .order_by(Staff.shift, Staff.id)
        .all()
    )
    for staff_member in assigned_staff:
        staff_by_shift[staff_member.shift].append(staff_member)

    return render_template(
        "location_view.html",
        row=row,
        staff_by_shift=staff_by_shift,
        location_shifts=set(row.shifts.split(",")) if row.shifts else set(),
    )


def location_form_values():
    return {
        "code": request.form.get("code", "").strip(),
        "name": request.form.get("name", "").strip(),
        "start_date": request.form.get("start_date", "").strip(),
        "end_contract_date": request.form.get(
            "end_contract_date",
            ""
        ).strip(),
        "shifts": [
            shift.strip().upper()
            for shift in request.form.getlist("shifts")
            if shift.strip().upper() in {"A", "B", "C"}
        ],
        "contract_staff_amount": request.form.get(
            "contract_staff_amount",
            ""
        ).strip(),
        "staff_variance": request.form.get(
            "staff_variance",
            ""
        ).strip(),
    }


def validate_location_form(values):
    if (
        not values["code"]
        or len(values["code"]) > 20
        or not values["name"]
        or len(values["name"]) > 100
    ):
        return "Location code (1-20 characters) and name (1-100 characters) are required."
    if not values["shifts"]:
        return "Select at least one shift: A, B, or C."

    try:
        start_date = (
            datetime.strptime(values["start_date"], "%Y-%m-%d").date()
            if values["start_date"] else None
        )
        end_contract_date = (
            datetime.strptime(
                values["end_contract_date"],
                "%Y-%m-%d"
            ).date()
            if values["end_contract_date"] else None
        )
        contract_staff_amount = int(values["contract_staff_amount"] or "0")
        staff_variance = int(values["staff_variance"] or "0")
    except ValueError:
        return "Enter valid dates and whole-number staff amounts."

    if contract_staff_amount < 0:
        return "Contract staff amount cannot be negative."
    if start_date and end_contract_date and end_contract_date < start_date:
        return "End contract date cannot be earlier than start date."
    return None


@app.route("/location/add", methods=["GET", "POST"])
@requires_access("location", "edit")
def add_location():
    if request.method == "GET":
        return render_template(
            "location_detail.html",
            row=None,
            form_data={},
            is_new=True,
        )

    values = location_form_values()
    error = validate_location_form(values)
    if error:
        flash(error, "error")
        return render_template(
            "location_detail.html",
            row=None,
            form_data=values,
            is_new=True,
        ), 400
    if db.session.get(Location, values["code"]):
        flash("Location code already exists.", "error")
        return render_template(
            "location_detail.html",
            row=None,
            form_data=values,
            is_new=True,
        ), 400

    row = Location()
    row.code = values["code"]
    row.name = values["name"]
    row.start_date = values["start_date"] or None
    row.end_contract_date = values["end_contract_date"] or None
    row.shifts = ",".join(values["shifts"])
    row.shift = values["shifts"][0]
    row.contract_staff_amount = int(values["contract_staff_amount"] or "0")
    row.staff_variance = int(values["staff_variance"] or "0")
    row.is_active = True
    db.session.add(row)
    db.session.commit()
    flash("Location added successfully.", "success")
    return redirect(url_for("location"))


@app.route(
    "/location/<location_code>/deactivate",
    methods=["GET", "POST"]
)
@requires_access("location", "edit")
def deactivate_location(location_code):
    row = db.session.get(Location, location_code)
    if row is None:
        abort(404)
    if not row.is_active:
        flash("This location is already deactivated.", "error")
        return redirect(url_for("location", section="deactivated"))

    assigned_staff_count = Staff.query.filter_by(
        location_code=row.code
    ).count()
    if assigned_staff_count:
        flash(
            "Location is in use and has staff assigned, so it cannot be deactivated.",
            "error"
        )
        return redirect(url_for("location", section="active"))

    if request.method == "POST":
        end_contract_date = request.form.get(
            "end_contract_date",
            ""
        ).strip()
        try:
            parsed_end_date = datetime.strptime(
                end_contract_date,
                "%Y-%m-%d"
            ).date()
            start_date = (
                datetime.strptime(row.start_date, "%Y-%m-%d").date()
                if row.start_date else None
            )
        except ValueError:
            flash("Choose a valid end contract date.", "error")
            return render_template(
                "location_deactivate.html",
                row=row,
                end_contract_date=end_contract_date,
            ), 400

        if start_date and parsed_end_date < start_date:
            flash(
                "End contract date cannot be earlier than location start date.",
                "error"
            )
            return render_template(
                "location_deactivate.html",
                row=row,
                end_contract_date=end_contract_date,
            ), 400

        row.end_contract_date = parsed_end_date.isoformat()
        row.is_active = False
        db.session.commit()
        flash("Location deactivated successfully.", "success")
        return redirect(url_for("location", section="deactivated"))

    return render_template(
        "location_deactivate.html",
        row=row,
        end_contract_date="",
    )


@app.route("/location/<location_code>/edit", methods=["GET", "POST"])
@requires_access("location", "edit")
def edit_location(location_code):
    row = db.session.get(Location, location_code)
    if row is None:
        abort(404)

    if request.method == "POST":
        values = location_form_values()
        error = validate_location_form(values)
        if error:
            flash(error, "error")
            return render_template(
                "location_detail.html",
                row=row,
                form_data=values,
                is_new=False,
            ), 400

        existing = db.session.get(Location, values["code"])
        if existing is not None and existing.code != row.code:
            flash("That location code already exists.", "error")
            return render_template(
                "location_detail.html",
                row=row,
                form_data=values,
                is_new=False,
            ), 400

        mismatched_staff = (
            Staff.query
            .filter_by(location_code=row.code)
            .filter(~Staff.shift.in_(values["shifts"]))
            .order_by(Staff.id)
            .all()
        )
        if mismatched_staff:
            staff_ids = ", ".join(staff_member.id for staff_member in mismatched_staff)
            flash(
                "Cannot disable the assigned shift for staff: "
                f"{staff_ids}.",
                "error",
            )
            return render_template(
                "location_detail.html",
                row=row,
                form_data=values,
                is_new=False,
            ), 400

        old_code = row.code

        row.code = values["code"]
        row.name = values["name"]
        row.start_date = values["start_date"] or None
        row.end_contract_date = values["end_contract_date"] or None
        row.shifts = ",".join(values["shifts"])
        row.shift = values["shifts"][0]
        row.contract_staff_amount = int(
            values["contract_staff_amount"] or "0"
        )
        row.staff_variance = int(values["staff_variance"] or "0")

        if values["code"] != old_code:
            Staff.query.filter_by(location_code=old_code).update(
                {Staff.location_code: values["code"]},
                synchronize_session=False,
            )

        db.session.commit()
        flash("Location details updated successfully.", "success")
        return redirect(url_for(
            "location",
            section="active" if row.is_active else "deactivated"
        ))

    return render_template(
        "location_detail.html",
        row=row,
        form_data={},
        is_new=False,
    )


@app.route("/late")
@requires_access("late")
def late():
    rows = TotalLate.query.all()
    return render_template(
        "late.html",
        rows=rows
    )

@app.route(
    "/late/add",
    methods=["POST"]
)
@requires_access("late", "edit")
def add_late():
    staff_id = request.form["staff_id"].strip()
    try:
        minutes = int(request.form["minutes"])
    except (KeyError, ValueError):
        flash("Minutes must be a whole number", "error")
        return redirect("/late")

    if minutes < 0:
        flash("Minutes cannot be negative", "error")
        return redirect("/late")
    if not db.session.get(Staff, staff_id):
        flash("Staff ID does not exist", "error")
        return redirect("/late")

    row = TotalLate()
    row.staff_id = staff_id
    row.minutes = minutes

    db.session.add(row)
    db.session.commit()

    flash("Late minutes added successfully.", "success")
    return redirect("/late")

@app.route("/leave")
@requires_access("leave")
def leave():
    rows = LeaveRecord.query.all()
    return render_template(
        "leave.html",
        rows=rows
    )

@app.route(
    "/leave/add",
    methods=["POST"]
)
@requires_access("leave", "edit")
def add_leave():
    staff_id = request.form["staff_id"].strip()
    leave_date = request.form["leave_date"].strip()
    leave_type = request.form["leave_type"].strip().upper()

    if not db.session.get(Staff, staff_id):
        flash("Staff ID does not exist", "error")
        return redirect("/leave")
    if not leave_date:
        flash("Leave date is required", "error")
        return redirect("/leave")
    if leave_type not in {"ABSENT", "FIRST_HALF", "SECOND_HALF"}:
        flash("Invalid leave type", "error")
        return redirect("/leave")

    row = LeaveRecord()
    row.staff_id = staff_id
    row.leave_date = leave_date
    row.leave_type = leave_type

    db.session.add(row)
    db.session.commit()

    flash("Leave record added successfully.", "success")
    return redirect("/leave")


@app.route("/day-off")
@requires_access("day_off")
def day_off():
    rows = DayOffRecord.query.order_by(
        DayOffRecord.day_off_date,
        DayOffRecord.staff_id,
    ).all()
    monthly_rules = MonthlyDayOffRule.query.order_by(
        MonthlyDayOffRule.staff_id,
    ).all()
    return render_template(
        "day_off.html",
        rows=rows,
        monthly_rules=monthly_rules,
    )


def build_day_off_schedules(location_code, month_dates, month_start, month_end):
    schedules = [
        {"title": "Shift A Male", "shift": "A", "gender": "M", "staff": []},
        {"title": "Shift A Female", "shift": "A", "gender": "F", "staff": []},
        {"title": "Shift B", "shift": "B", "gender": None, "staff": []},
        {"title": "Shift C", "shift": "C", "gender": None, "staff": []},
    ]

    day_offs = load_day_off_records(month_start, month_end)
    schedule_orders = {
        rule.staff_id: rule.schedule_order
        for rule in MonthlyDayOffRule.query.all()
    }
    for staff in sorted(
        load_staff(location_code),
        key=lambda row: row["id"],
    ):
        active_start, active_end = staff_report_dates(
            staff,
            month_start,
            month_end,
        )
        if active_start > active_end:
            continue

        schedule = next(
            (
                group for group in schedules
                if group["shift"] == staff["shift"]
                and (
                    group["gender"] is None
                    or group["gender"] == staff["gender"]
                )
            ),
            None,
        )
        if schedule is None:
            continue

        schedule["staff"].append({
            "id": staff["id"],
            "name": staff["name"],
            "gender": staff["gender"],
            "schedule_order": schedule_orders.get(staff["id"]),
            "day_off_dates": {
                report_date.isoformat()
                for report_date in month_dates
                if (
                    active_start <= report_date <= active_end
                    and (staff["id"], report_date.isoformat()) in day_offs
                )
            },
        })

    for schedule in schedules:
        schedule["staff"].sort(
            key=lambda staff: (
                staff["schedule_order"] is None,
                staff["schedule_order"] or 0,
                staff["id"],
            )
        )
    return schedules


@app.route("/day-off/schedule")
@requires_access("day_off")
def schedule_day_off():
    today = datetime.now().date()
    submitted_month = request.args.get("month", "").strip()
    month_value = submitted_month or today.strftime("%Y-%m")
    location_code = request.args.get("location_code", "").strip()
    if request.args.get("show_schedule") == "1" and (
        not location_code or not submitted_month
    ):
        flash("Please choose a location and month.", "error")
        location_code = ""

    try:
        month_start = datetime.strptime(month_value, "%Y-%m").date()
    except ValueError:
        flash("Choose a valid month.", "error")
        month_start = today.replace(day=1)
        month_value = month_start.strftime("%Y-%m")

    month_end = month_start.replace(
        day=monthrange(month_start.year, month_start.month)[1]
    )
    month_dates = [
        month_start.replace(day=day_number)
        for day_number in range(1, month_end.day + 1)
    ]
    active_locations = Location.query.filter_by(
        is_active=True
    ).order_by(Location.code).all()
    selected_location = None
    if location_code:
        selected_location = Location.query.filter_by(
            code=location_code,
            is_active=True,
        ).first()
        if selected_location is None:
            flash("Choose an active location.", "error")
            location_code = ""

    if selected_location:
        schedules = build_day_off_schedules(
            selected_location.code,
            month_dates,
            month_start,
            month_end,
        )
    else:
        schedules = []

    days = [
        {
            "date": report_date,
            "number": report_date.day,
            "is_sunday": report_date.weekday() == 6,
            "is_today": report_date == today,
        }
        for report_date in month_dates
    ]
    return render_template(
        "day_off_schedule.html",
        schedules=schedules,
        active_locations=active_locations,
        selected_location=selected_location,
        location_code=location_code,
        days=days,
        month_value=month_value,
        month_label=month_start.strftime("%B %Y"),
    )


@app.route("/day-off/schedule/export")
@requires_access("day_off")
def export_day_off_schedule():
    location_code = request.args.get("location_code", "").strip()
    month_value = request.args.get("month", "").strip()
    if not location_code or not month_value:
        flash("Please choose a location and month.", "error")
        return redirect(url_for("schedule_day_off"))

    try:
        month_start = datetime.strptime(month_value, "%Y-%m").date()
    except ValueError:
        flash("Choose a valid month.", "error")
        return redirect(url_for(
            "schedule_day_off",
            location_code=location_code,
        ))

    selected_location = Location.query.filter_by(
        code=location_code,
        is_active=True,
    ).first()
    if selected_location is None:
        flash("Choose an active location.", "error")
        return redirect(url_for("schedule_day_off", month=month_value))

    month_end = month_start.replace(
        day=monthrange(month_start.year, month_start.month)[1]
    )
    month_dates = [
        month_start.replace(day=day_number)
        for day_number in range(1, month_end.day + 1)
    ]
    schedules = build_day_off_schedules(
        selected_location.code,
        month_dates,
        month_start,
        month_end,
    )
    output = generate_day_off_schedule_excel(schedules, month_dates)
    location_label = "".join(
        character
        for character in selected_location.code
        if character.isalnum() or character in "-_"
    ) or "location"

    return send_file(
        output,
        mimetype=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        ),
        as_attachment=True,
        download_name=(
            f"Day_Off_Schedule_{location_label}_{month_value}.xlsx"
        ),
    )


@app.route(
    "/day-off/add",
    methods=["POST"]
)
@requires_access("day_off", "edit")
def add_day_off():
    staff_id = request.form.get("staff_id", "").strip()
    day_off_date = request.form.get("day_off_date", "").strip()
    replace_existing = request.form.get("replace_existing") == "1"

    if not db.session.get(Staff, staff_id):
        flash("Staff ID does not exist.", "error")
        return redirect("/day-off")

    try:
        day_off_date = datetime.strptime(
            day_off_date,
            "%Y-%m-%d",
        ).date().isoformat()
    except ValueError:
        flash("Choose a valid day-off date.", "error")
        return redirect("/day-off")

    existing = DayOffRecord.query.filter_by(
        staff_id=staff_id,
        day_off_date=day_off_date,
    ).first()
    if existing:
        if replace_existing:
            flash("Staff day off updated successfully.", "success")
            return redirect("/day-off")

        rows = DayOffRecord.query.order_by(
            DayOffRecord.day_off_date,
            DayOffRecord.staff_id,
        ).all()
        return render_template(
            "day_off.html",
            rows=rows,
            monthly_rules=MonthlyDayOffRule.query.order_by(
                MonthlyDayOffRule.staff_id,
            ).all(),
            duplicate_confirm=True,
            form_staff_id=staff_id,
            form_day_off_date=day_off_date,
        )

    row = DayOffRecord()
    row.staff_id = staff_id
    row.day_off_date = day_off_date
    db.session.add(row)
    db.session.commit()
    flash("Day off added successfully.", "success")
    return redirect("/day-off")


@app.route(
    "/day-off/monthly/add",
    methods=["POST"]
)
@requires_access("day_off", "edit")
def add_monthly_day_off():
    staff_id = request.form.get("monthly_staff_id", "").strip()
    order_value = request.form.get("schedule_order", "").strip()
    start_date_value = request.form.get("start_date", "").strip()

    if not db.session.get(Staff, staff_id):
        flash("Staff ID does not exist.", "error")
        return redirect("/day-off")

    try:
        schedule_order = int(order_value)
    except ValueError:
        schedule_order = 0
    if schedule_order < 1:
        flash("Schedule order must be a positive whole number.", "error")
        return redirect("/day-off")

    try:
        start_date = datetime.strptime(
            start_date_value,
            "%Y-%m-%d",
        ).date()
    except ValueError:
        flash("Choose a valid start date.", "error")
        return redirect("/day-off")

    existing = MonthlyDayOffRule.query.filter_by(
        staff_id=staff_id,
    ).first()
    if existing:
        if request.form.get("replace_existing") != "1":
            return render_template(
                "day_off.html",
                rows=DayOffRecord.query.order_by(
                    DayOffRecord.day_off_date,
                    DayOffRecord.staff_id,
                ).all(),
                monthly_rules=MonthlyDayOffRule.query.order_by(
                    MonthlyDayOffRule.staff_id,
                ).all(),
                monthly_duplicate_confirm=True,
                monthly_staff_id=staff_id,
                monthly_start_date=start_date.isoformat(),
                monthly_schedule_order=schedule_order,
            )
        existing.start_date = start_date.isoformat()
        existing.day_of_month = start_date.day
        existing.schedule_order = schedule_order
        db.session.commit()
        flash("Current-month day-off repeat updated.", "success")
        return redirect("/day-off")

    row = MonthlyDayOffRule()
    row.staff_id = staff_id
    row.day_of_month = start_date.day
    row.start_date = start_date.isoformat()
    row.schedule_order = schedule_order
    db.session.add(row)
    db.session.commit()
    flash("Current-month day-off repeat added.", "success")
    return redirect("/day-off")


@app.route(
    "/day-off/monthly/<int:rule_id>/edit",
    methods=["GET", "POST"]
)
@requires_access("day_off", "edit")
def edit_monthly_day_off(rule_id):
    row = db.session.get(MonthlyDayOffRule, rule_id)
    if row is None:
        abort(404)

    if request.method == "POST":
        staff_id = request.form.get("monthly_staff_id", "").strip()
        order_value = request.form.get("schedule_order", "").strip()
        start_date_value = request.form.get("start_date", "").strip()
        if not db.session.get(Staff, staff_id):
            flash("Staff ID does not exist.", "error")
            return redirect(url_for("edit_monthly_day_off", rule_id=rule_id))

        try:
            schedule_order = int(order_value)
        except ValueError:
            schedule_order = 0
        if schedule_order < 1:
            flash("Schedule order must be a positive whole number.", "error")
            return redirect(url_for("edit_monthly_day_off", rule_id=rule_id))

        try:
            start_date = datetime.strptime(
                start_date_value,
                "%Y-%m-%d",
            ).date()
        except ValueError:
            flash("Choose a valid start date.", "error")
            return redirect(url_for("edit_monthly_day_off", rule_id=rule_id))

        existing = MonthlyDayOffRule.query.filter(
            MonthlyDayOffRule.id != rule_id,
            MonthlyDayOffRule.staff_id == staff_id,
        ).first()
        if existing:
            if request.form.get("replace_existing") != "1":
                return render_template(
                    "day_off.html",
                    rows=DayOffRecord.query.order_by(
                        DayOffRecord.day_off_date,
                        DayOffRecord.staff_id,
                    ).all(),
                    monthly_rules=MonthlyDayOffRule.query.order_by(
                        MonthlyDayOffRule.staff_id,
                    ).all(),
                    monthly_edit_rule=row,
                    monthly_duplicate_confirm=True,
                    monthly_staff_id=staff_id,
                    monthly_start_date=start_date.isoformat(),
                    monthly_schedule_order=schedule_order,
                )
            existing.start_date = start_date.isoformat()
            existing.day_of_month = start_date.day
            existing.schedule_order = schedule_order
            db.session.delete(row)
            db.session.commit()
            flash("Current-month day-off repeat updated.", "success")
            return redirect("/day-off")

        row.staff_id = staff_id
        row.day_of_month = start_date.day
        row.start_date = start_date.isoformat()
        row.schedule_order = schedule_order
        db.session.commit()
        flash("Current-month day-off repeat updated.", "success")
        return redirect("/day-off")

    return render_template(
        "day_off.html",
        rows=DayOffRecord.query.order_by(
            DayOffRecord.day_off_date,
            DayOffRecord.staff_id,
        ).all(),
        monthly_rules=MonthlyDayOffRule.query.order_by(
            MonthlyDayOffRule.staff_id,
        ).all(),
        monthly_edit_rule=row,
    )


@app.route(
    "/day-off/monthly/<int:rule_id>/delete",
    methods=["POST"]
)
@requires_access("day_off", "edit")
def delete_monthly_day_off(rule_id):
    row = db.session.get(MonthlyDayOffRule, rule_id)
    if row is None:
        abort(404)
    db.session.delete(row)
    db.session.commit()
    flash("Monthly day-off rule removed.", "success")
    return redirect("/day-off")


@app.route(
    "/day-off/<int:record_id>/edit",
    methods=["GET", "POST"]
)
@requires_access("day_off", "edit")
def edit_day_off(record_id):
    row = db.session.get(DayOffRecord, record_id)
    if row is None:
        abort(404)

    if request.method == "POST":
        staff_id = request.form.get("staff_id", "").strip()
        day_off_date = request.form.get("day_off_date", "").strip()

        if not db.session.get(Staff, staff_id):
            flash("Staff ID does not exist.", "error")
            return render_template(
                "day_off_edit.html",
                row=row,
                form_staff_id=staff_id,
                form_day_off_date=day_off_date,
            ), 400

        try:
            day_off_date = datetime.strptime(
                day_off_date,
                "%Y-%m-%d",
            ).date().isoformat()
        except ValueError:
            flash("Choose a valid day-off date.", "error")
            return render_template(
                "day_off_edit.html",
                row=row,
                form_staff_id=staff_id,
                form_day_off_date=day_off_date,
            ), 400

        existing = DayOffRecord.query.filter(
            DayOffRecord.id != record_id,
            DayOffRecord.staff_id == staff_id,
            DayOffRecord.day_off_date == day_off_date,
        ).first()
        if existing:
            if request.form.get("replace_existing") != "1":
                return render_template(
                    "day_off_edit.html",
                    row=row,
                    duplicate_confirm=True,
                    form_staff_id=staff_id,
                    form_day_off_date=day_off_date,
                )

            db.session.delete(existing)

        row.staff_id = staff_id
        row.day_off_date = day_off_date
        db.session.commit()
        flash("Staff day off updated successfully.", "success")
        return redirect("/day-off")

    return render_template(
        "day_off_edit.html",
        row=row,
    )


@app.route(
    "/day-off/<int:record_id>/delete",
    methods=["POST"]
)
@requires_access("day_off", "edit")
def delete_day_off(record_id):
    row = db.session.get(DayOffRecord, record_id)
    if row is None:
        abort(404)
    staff_id = row.staff_id
    day_off_date = row.day_off_date
    db.session.delete(row)
    db.session.commit()
    flash(
        f"Day off for staff {staff_id} on {day_off_date} removed.",
        "success",
    )
    return redirect("/day-off")


@app.route("/generate")
@requires_access("Report")
def generate_page():
    today = datetime.today().date()
    default_start_date = today.replace(day=1).isoformat()
    default_end_date = today.isoformat()
    report_section = request.args.get("section", "total")
    if report_section not in {"total", "location"}:
        flash("Choose a valid report section.", "error")
        report_section = "total"

    if "start_date" in request.args or "end_date" in request.args:
        start_date_value = request.args.get("start_date", "")
        end_date_value = request.args.get("end_date", "")
    else:
        start_date_value = default_start_date
        end_date_value = default_end_date

    page_size_options = list(range(10, 101, 10))
    report_error = None
    requested_location_code = request.args.get("location_code", "").strip()
    selected_location_code = ""
    if report_section == "location" and requested_location_code:
        selected_location = Location.query.filter_by(
            code=requested_location_code,
            is_active=True
        ).first()
        if selected_location is None:
            report_error = "Choose an active location to view its report."
        else:
            selected_location_code = selected_location.code

    seed_value = request.args.get("seed")
    try:
        report_seed = (
            secrets.randbits(64)
            if seed_value is None
            else int(seed_value)
        )
    except ValueError:
        report_seed = secrets.randbits(64)
        report_error = "Invalid report generation seed."

    try:
        page_size = int(request.args.get("per_page", "10"))
    except ValueError:
        page_size = 10
        report_error = "Choose a valid number of rows per page."
    if page_size not in page_size_options:
        page_size = 10
        report_error = "Choose a page size between 10 and 100."

    try:
        page_number = int(request.args.get("page", "1"))
    except ValueError:
        page_number = 1
        report_error = "Choose a valid report page."
    if page_number < 1:
        page_number = 1
        report_error = "Choose a valid report page."

    try:
        start_date = datetime.strptime(
            start_date_value,
            "%Y-%m-%d"
        ).date()
        end_date = datetime.strptime(
            end_date_value,
            "%Y-%m-%d"
        ).date()
        if end_date < start_date:
            report_error = "End date cannot be earlier than start date."
    except ValueError:
        start_date = None
        end_date = None
        report_error = "Choose valid start and end dates."

    preview_rows = []
    total_rows = 0
    total_pages = 0
    start_index = 0
    if (
        (report_section == "total" or selected_location_code)
        and report_error is None
        and start_date
        and end_date
    ):
        try:
            location_filter = (
                selected_location_code
                if report_section == "location"
                else None
            )
            total_rows = count_attendance_rows(
                start_date,
                end_date,
                location_filter
            )
            total_pages = (total_rows + page_size - 1) // page_size
            if total_pages and page_number > total_pages:
                report_error = "The requested report page is out of range."
            else:
                if total_pages == 0:
                    page_number = 1
                start_index = (page_number - 1) * page_size
                preview_rows = list(islice(
                    iter_attendance_rows(
                        start_date,
                        end_date,
                        report_seed,
                        location_filter
                    ),
                    start_index,
                    start_index + page_size
                ))
        except ValueError as error:
            report_error = str(error)
            total_rows = 0
            total_pages = 0
            preview_rows = []

    return render_template(
        "generate.html",
        report_section=report_section,
        selected_location_code=selected_location_code,
        start_date_value=start_date_value,
        end_date_value=end_date_value,
        locations=Location.query.filter_by(is_active=True).order_by(
            Location.code
        ).all(),
        page_size=page_size,
        page_size_options=page_size_options,
        page_number=page_number,
        total_rows=total_rows,
        total_pages=total_pages,
        shown_start=start_index + 1 if preview_rows else 0,
        shown_end=start_index + len(preview_rows),
        preview_rows=preview_rows,
        report_headers=MAIN_HEADERS,
        report_error=report_error,
        report_seed=report_seed,
        page_numbers=pagination_page_numbers(page_number, total_pages),
    )

@app.route(
    "/generate_excel",
    methods=["POST"]
)
@requires_access("Report", "edit")
def generate_excel():
    report_section = request.form.get("report_type", "total").strip()
    if report_section not in {"total", "location"}:
        flash("Choose a valid report type.", "error")
        return redirect(url_for("generate_page", section="total"))

    location_code = request.form.get("location_code", "").strip() or None
    if report_section == "location" and location_code is None:
        flash("Choose a location to export its report.", "error")
        return redirect(url_for("generate_page", section="location"))
    if report_section == "total" and location_code is not None:
        flash("Invalid report selection.", "error")
        return redirect(url_for("generate_page", section="total"))

    try:
        start_date = datetime.strptime(
            request.form.get("start_date", ""),
            "%Y-%m-%d"
        ).date()
        end_date = datetime.strptime(
            request.form.get("end_date", ""),
            "%Y-%m-%d"
        ).date()
    except ValueError:
        flash("Choose valid start and end dates.", "error")
        return redirect(url_for("generate_page", section=report_section))

    if end_date < start_date:
        flash("End date cannot be earlier than start date.", "error")
        return redirect(url_for("generate_page", section=report_section))

    seed_value = request.form.get("seed")
    try:
        report_seed = int(seed_value) if seed_value is not None else None
    except ValueError:
        flash("Invalid report generation seed.", "error")
        return redirect(url_for("generate_page", section=report_section))

    if location_code is not None:
        location = Location.query.filter_by(
            code=location_code,
            is_active=True
        ).first()
        if location is None:
            flash("Choose an active location for the location report.", "error")
            return redirect(url_for("generate_page", section=report_section))

    try:
        file_path = generate_attendance(
            start_date,
            end_date,
            report_seed,
            location_code
        )
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for(
            "generate_page",
            section=report_section,
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
            seed=report_seed,
            location_code=location_code,
        ))

    return send_file(
        file_path,
        as_attachment=True
    )


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.current_user is not None:
        return redirect(landing_url(g.current_user))
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(username=username).first()
        if user and user.is_active and check_password_hash(
            user.password_hash,
            password
        ):
            session.clear()
            session["user_id"] = user.id
            return redirect(landing_url(user))
        flash("Invalid username or password.", "error")
    return render_template(
        "login.html",
        admin_configured=User.query.filter_by(is_admin=True).count() > 0
    )


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("login"))


@app.route("/no-access")
def no_access():
    if g.current_user is None:
        return redirect(url_for("login"))
    return render_template(
        "no_access.html",
        message=(
            "Your account is active, but an administrator has not granted "
            "access to any section."
        )
    ), 403


@app.route("/admin")
@requires_admin
def admin():
    users = User.query.order_by(User.username).all()
    permissions = {}
    for user in users:
        permissions[user.id] = {
            entry.section: entry
            for entry in UserPermission.query.filter_by(
                user_id=user.id
            ).all()
        }
    return render_template(
        "admin.html",
        users=users,
        permissions=permissions,
    )


@app.route("/admin/users", methods=["POST"])
@requires_admin
def create_user():
    username = request.form.get("username", "").strip().lower()
    password = request.form.get("password", "")
    if not re.fullmatch(r"[a-z0-9_-]{3,40}", username):
        flash(
            "Username must be 3-40 characters using letters, numbers, "
            "underscores, or hyphens.",
            "error"
        )
        return redirect(url_for("admin"))
    if len(password) < 10:
        flash("Password must be at least 10 characters.", "error")
        return redirect(url_for("admin"))
    if User.query.filter_by(username=username).first():
        flash("That username already exists.", "error")
        return redirect(url_for("admin"))

    user = User()
    user.username = username
    user.password_hash = generate_password_hash(password)
    user.is_admin = request.form.get("is_admin") == "on"
    user.is_active = True
    db.session.add(user)
    db.session.flush()
    for section in SECTIONS:
        can_edit = request.form.get(f"edit_{section}") == "on"
        can_view = (
            request.form.get(f"view_{section}") == "on"
            or can_edit
        )
        if can_view or can_edit:
            permission = UserPermission()
            permission.user_id = user.id
            permission.section = section
            permission.can_view = can_view
            permission.can_edit = can_edit
            db.session.add(permission)
    db.session.commit()
    flash(f"Account '{username}' created.", "success")
    return redirect(url_for("admin"))


@app.route("/admin/users/<int:user_id>/update", methods=["POST"])
@requires_admin
def update_user(user_id):
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)

    is_admin = request.form.get("is_admin") == "on"
    is_active = request.form.get("is_active") == "on"
    new_password = request.form.get("password", "")
    if new_password and len(new_password) < 10:
        flash("A reset password must be at least 10 characters.", "error")
        return redirect(url_for("admin"))

    if user.is_admin and user.is_active and (not is_admin or not is_active):
        active_admins = User.query.filter_by(
            is_admin=True,
            is_active=True
        ).count()
        if active_admins <= 1:
            flash("You cannot deactivate or demote the last active admin.", "error")
            return redirect(url_for("admin"))

    user.is_admin = is_admin
    user.is_active = is_active
    if new_password:
        user.password_hash = generate_password_hash(new_password)
    for section in SECTIONS:
        can_edit = request.form.get(f"edit_{section}") == "on"
        can_view = (
            request.form.get(f"view_{section}") == "on"
            or can_edit
        )
        access = UserPermission.query.filter_by(
            user_id=user.id,
            section=section
        ).first()
        if can_view or can_edit:
            if access is None:
                access = UserPermission()
                access.user_id = user.id
                access.section = section
                db.session.add(access)
            access.can_view = can_view
            access.can_edit = can_edit
        elif access is not None:
            db.session.delete(access)

    db.session.commit()
    flash(f"Account '{user.username}' updated.", "success")
    return redirect(url_for("admin"))


if __name__ == "__main__":
    with app.app_context():
        db.create_all()
    app.run(
        debug=True
    )