from database import db
from sqlalchemy import UniqueConstraint


class Staff(db.Model):

    __tablename__ = "staff"

    id = db.Column(
        db.String(20),
        primary_key=True
    )

    name = db.Column(
        db.String(100),
        nullable=False
    )

    gender = db.Column(
        db.String(1),
        nullable=False
    )

    shift = db.Column(
        db.String(1),
        nullable=False
    )

    start_date = db.Column(
        db.String(20)
    )

    stop_date = db.Column(
        db.String(20)
    )

    location_code = db.Column(
        db.String(20),
        db.ForeignKey("location.code")
    )

    def __repr__(self):
        return f"<Staff {self.id}>"


class Location(db.Model):

    __tablename__ = "location"

    code = db.Column(
        db.String(20),
        primary_key=True
    )

    name = db.Column(
        db.String(100),
        nullable=False
    )

    start_date = db.Column(
        db.String(20)
    )

    end_contract_date = db.Column(
        db.String(20)
    )

    shifts = db.Column(
        db.String(20),
        nullable=False
    )

    shift = db.Column(
        db.String(1),
        nullable=False
    )

    contract_staff_amount = db.Column(
        db.Integer,
        nullable=False,
        default=0
    )

    staff_variance = db.Column(
        db.Integer,
        nullable=False,
        default=0
    )

    is_active = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    def __repr__(self):
        return f"<Location {self.code}>"



class TotalLate(db.Model):

    __tablename__ = "total_late"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    staff_id = db.Column(
        db.String(20),
        nullable=False
    )

    minutes = db.Column(
        db.Integer,
        nullable=False
    )



class LeaveRecord(db.Model):

    __tablename__ = "leave_record"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    staff_id = db.Column(
        db.String(20),
        nullable=False
    )

    leave_date = db.Column(
        db.String(20),
        nullable=False
    )

    leave_type = db.Column(
        db.String(20),
        nullable=False
    )


class DayOffRecord(db.Model):

    __tablename__ = "day_off_record"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    staff_id = db.Column(
        db.String(20),
        nullable=False
    )

    day_off_date = db.Column(
        db.String(20),
        nullable=False
    )


class MonthlyDayOffRule(db.Model):

    __tablename__ = "monthly_day_off_rule"
    __table_args__ = (
        UniqueConstraint("staff_id"),
    )

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    staff_id = db.Column(
        db.String(20),
        nullable=False
    )

    # Kept for existing SQLite tables; start_date defines the recurrence.
    day_of_month = db.Column(
        db.Integer,
        nullable=False
    )

    start_date = db.Column(
        db.String(10),
        nullable=False
    )

    schedule_order = db.Column(
        db.Integer,
        nullable=True
    )


class User(db.Model):

    __tablename__ = "users"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    username = db.Column(
        db.String(40),
        nullable=False,
        unique=True
    )

    password_hash = db.Column(
        db.String(256),
        nullable=False
    )

    is_admin = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    is_active = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    def __repr__(self):
        return f"<User {self.username}>"


class UserPermission(db.Model):

    __tablename__ = "user_permissions"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "section",
            name="uq_user_permission_section"
        ),
    )

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )

    section = db.Column(
        db.String(30),
        nullable=False
    )

    can_view = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    can_edit = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )