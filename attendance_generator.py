# Imports
from datetime import (datetime, timedelta)
from calendar import monthrange

from pathlib import Path
from io import BytesIO
import hashlib
import random
from typing import Optional
from openpyxl import Workbook
from openpyxl.styles import (Font, PatternFill, Alignment)

from openpyxl.utils import (get_column_letter)
from models import (
    DayOffRecord,
    LeaveRecord,
    MonthlyDayOffRule,
    Staff,
    TotalLate,
)

# Constants
BREAK_MINUTES = 60
SHIFTS = {
    "A": ("06:00", "15:00"),
    "B": ("13:00", "22:00"),
    "C": ("22:00", "07:00")
}

FEMALE_SHIFT_A = (
    "09:00",
    "18:00"
)

# Header
MAIN_HEADERS = [
    "#", "Date", "Day Name", "Join", "Fix Join", "Staff ID",
    "Gender", "Shift", "Start Time", "End Time", "Break", "Work Hours",
    "Absent", "Work Full Hr", "Late Minute", "Random_Late", "Leave"
]

SCHEDULE_HEADERS = [
    "Date", "Staff ID", "Gender", "Shift", "Start Time", "End Time", "Break",
    "Work Hours","Absent", "Leave"
]

# Staff Loader
def load_staff(location_code=None):
    query = Staff.query
    if location_code is not None:
        query = query.filter_by(location_code=location_code)
    rows = query.all()
    result = []
    for row in rows:
        shift = row.shift
        gender = row.gender
        if shift == "A" and gender == "F":
            start_time = FEMALE_SHIFT_A[0]
            end_time = FEMALE_SHIFT_A[1]
        else:
            start_time = SHIFTS[shift][0]
            end_time = SHIFTS[shift][1]

        result.append(
            {
                "id": row.id,
                "name": row.name,
                "gender": gender,
                "shift": shift,
                "start_time": start_time,
                "end_time": end_time,
                "start_date": row.start_date,
                "stop_date": row.stop_date
            }
        )
    return result

# Late Loader
def load_total_late(staff_ids=None):
    result = {}
    rows = TotalLate.query.all()
    for row in rows:
        staff_id = str(row.staff_id)
        if staff_ids is not None and staff_id not in staff_ids:
            continue
        result[staff_id] = result.get(staff_id, 0) + row.minutes
    return result

#Leave Loader
def load_leave_records():
    absent_days = set()
    half_day_leave = {}
    rows = LeaveRecord.query.all()
    for row in rows:
        try:
            leave_date = datetime.strptime(
                row.leave_date,
                "%Y-%m-%d"
            ).date().isoformat()
        except ValueError:
            try:
                leave_date = datetime.strptime(
                    row.leave_date,
                    "%d/%m/%Y"
                ).date().isoformat()
            except ValueError:
                continue

        if row.leave_type == "ABSENT":
            absent_days.add(
                (
                    str(row.staff_id),
                    leave_date
                )
            )

        elif row.leave_type == "FIRST_HALF":
            half_day_leave[
                (
                    str(row.staff_id),
                    leave_date
                )
            ] = "first"

        elif row.leave_type == "SECOND_HALF":
            half_day_leave[
                (
                    str(row.staff_id),
                    leave_date
                )
            ] = "second"

    return (
        absent_days,
        half_day_leave
    )

# Day Off Loader
def load_day_off_records(start_date, end_date):
    day_offs = set()
    for row in DayOffRecord.query.all():
        try:
            day_off_date = datetime.strptime(
                row.day_off_date,
                "%Y-%m-%d",
            ).date().isoformat()
        except ValueError:
            try:
                day_off_date = datetime.strptime(
                    row.day_off_date,
                    "%d/%m/%Y",
                ).date().isoformat()
            except ValueError:
                continue
        day_offs.add((str(row.staff_id), day_off_date))

    rules = MonthlyDayOffRule.query.all()
    for rule in rules:
        try:
            rule_start = datetime.strptime(
                rule.start_date,
                "%Y-%m-%d",
            ).date()
        except ValueError:
            continue

        rule_end = rule_start.replace(
            day=monthrange(rule_start.year, rule_start.month)[1]
        )
        report_date = rule_start
        while report_date <= rule_end:
            if start_date <= report_date <= end_date:
                day_offs.add(
                    (str(rule.staff_id), report_date.isoformat())
                )
            report_date += timedelta(days=7)
    return day_offs

# Randomized Late Distribution
def randomized_late_by_day(
        total_minutes,
        days_in_range,
        excluded_days,
        rng: Optional[random.Random] = None,
        staff_id=None
):
    if total_minutes < 0:
        raise ValueError(
            f"Late minutes cannot be negative for staff {staff_id}."
        )
    if rng is None:
        rng = random.Random()

    late_by_day = [0] * days_in_range
    remaining = total_minutes
    eligible_days = [
        day_index
        for day_index in range(days_in_range)
        if day_index not in excluded_days
    ]
    if remaining and not eligible_days:
        raise ValueError(
            f"Cannot allocate {remaining} late minutes for staff {staff_id}: "
            "there are no eligible workdays in the selected report range."
        )
    if not eligible_days:
        return late_by_day

    while remaining > 0:
        day_index = rng.choice(eligible_days)
        amount = min(
            remaining,
            rng.randint(1, 15)
        )
        late_by_day[day_index] += amount
        remaining -= amount
    return late_by_day

# Delay Function
def delayed_start(
        start_time,
        late_minutes
):
    start = datetime.strptime(
        start_time,
        "%H:%M"
    )
    return (
        start +
        timedelta(
            minutes=late_minutes
        )
    ).strftime(
        "%H:%M"
    )

# Shift Generator
def randomized_shift_times(
        start_time,
        end_time,
        late_minutes,
        rng: Optional[random.Random] = None
):
    if rng is None:
        rng = random.Random()

    end = datetime.strptime(
        end_time,
        "%H:%M"
    )

    late_end = (
        end +
        timedelta(
            minutes=rng.randint(1, 9)
        )
    ).strftime(
        "%H:%M"
    )

    if late_minutes:
        return (
            delayed_start(
                start_time,
                late_minutes
            ),
            late_end
        )

    start = datetime.strptime(
        start_time,
        "%H:%M"
    )

    early_start = (
        start -
        timedelta(
            minutes=rng.randint(1, 5)
        )
    )

    return (
        early_start.strftime(
            "%H:%M"
        ),
        late_end
    )

# Half Day Shift Times
def half_day_shift_times(report_date, start_time, end_time, leave_period):
    start = datetime.combine(
        report_date,
        datetime.strptime(start_time, "%H:%M").time()
    )
    end = datetime.combine(
        report_date,
        datetime.strptime(end_time, "%H:%M").time()
    )
    if end <= start:
        end += timedelta(days=1)

    shift_minutes = int((end - start).total_seconds() // 60)
    midpoint = start + timedelta(minutes=shift_minutes // 2)
    if leave_period == "first":
        worked_start, worked_end = midpoint, end
    else:
        worked_start, worked_end = start, midpoint

    work_minutes = int((worked_end - worked_start).total_seconds() // 60)
    work_minutes -= BREAK_MINUTES // 2
    return (
        worked_start.strftime("%H:%M"),
        worked_end.strftime("%H:%M"),
        f"0:{BREAK_MINUTES // 2:02d}",
        f"{work_minutes // 60}:{work_minutes % 60:02d}",
    )
 # Excel Styling
def style_header(sheet):
    fill = PatternFill(
        "solid",
        fgColor="4472C4"
    )

    for cell in sheet[1]:
        cell.fill = fill
        cell.font = Font(
            bold=True,
            color="FFFFFF"
        )

        cell.alignment = Alignment(
            horizontal="center"
        )

# Auto Width
def autofit(sheet):
    for column in sheet.columns:
        width = max(
            len(str(cell.value))
            if cell.value
            else 0
            for cell in column
        )

        sheet.column_dimensions[
            get_column_letter(
                column[0].column
            )
        ].width = width + 2

# Day Off Schedule Generator
def generate_day_off_schedule_excel(schedules, month_dates):
    workbook = Workbook()
    first_sheet = workbook.active

    for index, schedule in enumerate(schedules):
        if not isinstance(schedule, dict):
            continue

        sheet = first_sheet if index == 0 and first_sheet is not None else workbook.create_sheet()
        title = schedule.get("title")
        sheet.title = (
            str(title).strip()[:31]
            if title is not None and str(title).strip()
            else "Day Off Schedule"
        )

        headers = ["Order", "Staff name", "Gender", "ID"] + month_dates
        for column, header in enumerate(headers, start=1):
            cell = sheet.cell(row=1, column=column, value=header)
            if column > 4:
                cell.number_format = "d ddd"

        style_header(sheet)

        for staff in schedule["staff"]:
            sheet.append([
                staff["schedule_order"]
                if staff["schedule_order"] is not None
                else "-",
                staff["name"],
                staff["gender"],
                staff["id"],
                *[
                    "Day off"
                    if report_date.isoformat() in staff["day_off_dates"]
                    else None
                    for report_date in month_dates
                ],
            ])

        for column, report_date in enumerate(month_dates, start=5):
            for row in range(1, sheet.max_row + 1):
                cell = sheet.cell(row=row, column=column)
                cell.alignment = Alignment(horizontal="center")
                if report_date.weekday() == 6:
                    cell.fill = PatternFill("solid", fgColor="E7E6E6")
                if cell.value == "Day off":
                    cell.fill = PatternFill("solid", fgColor="FCE4D6")

        sheet.freeze_panes = "E2"
        sheet.auto_filter.ref = sheet.dimensions
        autofit(sheet)

    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return output

# Date Parsing
def parse_staff_date(value, date_name, staff_id):
    if not value:
        return None

    for date_format in ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(value, date_format).date()
        except ValueError:
            continue

    raise ValueError(
        f"Invalid {date_name} for staff {staff_id}: {value!r}."
    )

# Staff Report Dates
def staff_report_dates(staff, report_start, report_end):
    staff_start = parse_staff_date(
        staff["start_date"],
        "start date",
        staff["id"]
    )
    staff_stop = parse_staff_date(
        staff["stop_date"],
        "stop date",
        staff["id"]
    )
    if staff_start and staff_stop and staff_start > staff_stop:
        raise ValueError(
            f"Start date is after stop date for staff {staff['id']}."
        )

    return (
        max(report_start, staff_start) if staff_start else report_start,
        min(report_end, staff_stop) if staff_stop else report_end,
    )

# Attendance Row Counting
def count_attendance_rows(start_date, end_date, location_code=None):
    if end_date < start_date:
        raise ValueError("End date cannot be earlier than start date.")

    days_in_range = 0
    day_offs = load_day_off_records(start_date, end_date)
    for staff in load_staff(location_code):
        active_start, active_end = staff_report_dates(
            staff,
            start_date,
            end_date
        )
        if active_start <= active_end:
            report_date = active_start
            while report_date <= active_end:
                if (staff["id"], report_date.isoformat()) not in day_offs:
                    days_in_range += 1
                report_date += timedelta(days=1)
    return days_in_range

# Attendance Row Iterator
def iter_attendance_rows(start_date, end_date, seed=None, location_code=None):
    if end_date < start_date:
        raise ValueError("End date cannot be earlier than start date.")

    days_in_range = (end_date - start_date).days + 1
    staff_rows = load_staff(location_code)
    total_late = load_total_late()
    absent_days, half_day_leave = load_leave_records()
    day_offs = load_day_off_records(start_date, end_date)
    rng = random.Random(seed)

    staff_schedules = []
    for staff in staff_rows:
        staff_id = staff["id"]
        active_start, active_end = staff_report_dates(
            staff,
            start_date,
            end_date
        )
        excluded_days = set()
        active_days = []
        for day_offset in range(days_in_range):
            report_date = start_date + timedelta(days=day_offset)
            leave_key = (staff_id, report_date.isoformat())
            if report_date < active_start or report_date > active_end:
                excluded_days.add(day_offset)
                continue
            if leave_key in day_offs:
                excluded_days.add(day_offset)
                continue
            active_days.append(day_offset)
            if leave_key in absent_days or leave_key in half_day_leave:
                excluded_days.add(day_offset)

        if active_days:
            late_by_day = randomized_late_by_day(
                total_late.get(staff_id, 0),
                days_in_range,
                excluded_days,
                rng,
                staff_id
            )
        else:
            late_by_day = [0] * days_in_range

        staff_schedules.append(
            (staff, active_start, active_end, late_by_day)
        )

    row_number = 0
    for day_offset in range(days_in_range):
        report_date = start_date + timedelta(days=day_offset)
        for staff, active_start, active_end, late_by_day in staff_schedules:
            if report_date < active_start or report_date > active_end:
                continue
            staff_id = staff["id"]
            if (staff_id, report_date.isoformat()) in day_offs:
                continue

            row_number += 1
            date_text = report_date.strftime("%d/%m/%Y")
            leave_key = (staff_id, report_date.isoformat())
            is_absent = leave_key in absent_days
            leave_period = half_day_leave.get(leave_key)
            join_text = f"{report_date.day} {report_date.strftime('%a')}"

            if is_absent:
                start_time = ""
                end_time = ""
                break_time = "0:00"
                work_hours = "0:00"
                work_full_hours = ""
                late_minutes = 0
                random_late = ""
                leave_text = ""
            elif leave_period:
                (
                    start_time,
                    end_time,
                    break_time,
                    work_hours,
                ) = half_day_shift_times(
                    report_date,
                    staff["start_time"],
                    staff["end_time"],
                    leave_period
                )
                work_full_hours = f"{start_time}-{end_time}"
                late_minutes = 0
                random_late = ""
                leave_text = f"{leave_period.title()} half"
            else:
                late_minutes = late_by_day[day_offset]
                start_time, end_time = randomized_shift_times(
                    staff["start_time"],
                    staff["end_time"],
                    late_minutes,
                    rng
                )
                break_time = "1:00"
                work_hours = "8:00"
                work_full_hours = f"{start_time}-{end_time}"
                random_late = "Late" if late_minutes else ""
                leave_text = ""

            yield [
                row_number,
                date_text,
                report_date.strftime("%A"),
                join_text,
                join_text,
                staff_id,
                staff["gender"],
                staff["shift"],
                start_time,
                end_time,
                break_time,
                work_hours,
                is_absent,
                work_full_hours,
                late_minutes,
                random_late,
                leave_text,
            ]

# Attendance Generator
def generate_attendance(start_date, end_date, seed=None, location_code=None):
    if location_code is None:
        late_totals = load_total_late()
    else:
        staff_ids = {
            staff["id"]
            for staff in load_staff(location_code)
        }
        late_totals = load_total_late(staff_ids)
    workbook = Workbook()
    sheet = workbook.active
    if sheet is None:
        sheet = workbook.create_sheet()
    sheet.title = "Main"

    for column, header in enumerate(MAIN_HEADERS, start=1):
        sheet.cell(row=1, column=column, value=header)

    style_header(sheet)

    schedule_sheet = workbook.create_sheet("Monthly Schedule")
    for column, header in enumerate(SCHEDULE_HEADERS, start=1):
        schedule_sheet.cell(row=1, column=column, value=header)

    for row in iter_attendance_rows(
        start_date,
        end_date,
        seed,
        location_code
    ):
        sheet.append(row)
        schedule_date = datetime.strptime(row[1], "%d/%m/%Y")
        schedule_sheet.append([
            schedule_date,
            row[5],
            row[6],
            row[7],
            row[8],
            row[9],
            row[10],
            row[11],
            row[12],
            row[16],
        ])
        schedule_sheet.cell(
            row=schedule_sheet.max_row,
            column=1
        ).number_format = "dd-mm-yyyy"

    late_sheet = workbook.create_sheet("Total_Late")
    late_sheet.append(["ID", "TOTAL_LATE_Minutes"])
    for staff_id, minutes in sorted(late_totals.items()):
        late_sheet.append([staff_id, minutes])

    for output_sheet in workbook.worksheets:
        style_header(output_sheet)
        output_sheet.freeze_panes = "A2"
        output_sheet.auto_filter.ref = output_sheet.dimensions
        autofit(output_sheet)

    output_folder = Path(__file__).parent / "generated"
    output_folder.mkdir(parents=True, exist_ok=True)

    location_suffix = ""
    if location_code is not None:
        location_label = "".join(
            character
            for character in location_code
            if character.isalnum() or character in "-_"
        ) or "location"
        location_hash = hashlib.sha256(
            location_code.encode("utf-8")
        ).hexdigest()[:8]
        location_suffix = f"_Location_{location_label}_{location_hash}"
    output_path = output_folder / (
        f"Attendance_{start_date:%Y%m%d}_to_{end_date:%Y%m%d}"
        f"{location_suffix}.xlsx"
    )
    workbook.save(output_path)

    return str(output_path)