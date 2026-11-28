"""Excel attendance report generation."""

from io import BytesIO

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill


def _safe_spreadsheet_text(value):
    """Prevent user-controlled strings from being interpreted as formulas."""
    text = "" if value is None else str(value)
    if text.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def create_attendance_workbook(lecture, rows):
    """Build an in-memory xlsx with a roster and summary worksheet."""
    present_count = sum(1 for row in rows if row.get("status") == "Present")
    total_count = len(rows)
    rate = (present_count / total_count * 100) if total_count else 0

    safe_rows = []
    for row in rows:
        safe_rows.append(
            {
                "Student ID": _safe_spreadsheet_text(row.get("student_id")),
                "Student name": _safe_spreadsheet_text(row.get("student_name")),
                "Email": _safe_spreadsheet_text(row.get("email")),
                "Status": row.get("status", "Absent"),
                "Check-in time (UTC)": row.get("checked_at") or "",
                "Method": row.get("method") or "",
            }
        )

    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        pd.DataFrame(safe_rows, columns=[
            "Student ID", "Student name", "Email", "Status", "Check-in time (UTC)", "Method"
        ]).to_excel(writer, sheet_name="Attendance", index=False)
        summary = pd.DataFrame(
            [
                ("Lecture", _safe_spreadsheet_text(lecture.title)),
                ("Course code", _safe_spreadsheet_text(lecture.course_code)),
                ("Started (UTC)", lecture.started_at.isoformat() + "Z"),
                ("Ended (UTC)", lecture.ends_at.isoformat() + "Z"),
                ("Duration (minutes)", lecture.duration_minutes),
                ("Registered students", total_count),
                ("Present", present_count),
                ("Absent", total_count - present_count),
                ("Attendance rate", f"{rate:.1f}%"),
            ],
            columns=["Summary", "Value"],
        )
        summary.to_excel(writer, sheet_name="Summary", index=False)

        header_fill = PatternFill("solid", fgColor="0B2430")
        header_font = Font(color="FFFFFF", bold=True)
        for sheet in writer.book.worksheets:
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
            for cell in sheet[1]:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(vertical="center")
            for column_cells in sheet.columns:
                width = min(max(max(len(str(cell.value or "")) for cell in column_cells) + 2, 12), 48)
                sheet.column_dimensions[column_cells[0].column_letter].width = width

    output.seek(0)
    return output


def create_doctor_bus_workbook(assignments):
    """Build a simple spreadsheet of doctor names and their assigned buses."""
    rows = [
        {
            "Doctor name": _safe_spreadsheet_text(item.doctor_name),
            "Bus": _safe_spreadsheet_text(item.bus),
        }
        for item in assignments
    ]

    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        sheet = "Doctor buses"
        pd.DataFrame(rows, columns=["Doctor name", "Bus"]).to_excel(
            writer, sheet_name=sheet, index=False
        )
        worksheet = writer.book[sheet]
        worksheet.freeze_panes = "A2"
        worksheet.auto_filter.ref = worksheet.dimensions
        for cell in worksheet[1]:
            cell.fill = PatternFill("solid", fgColor="0B2430")
            cell.font = Font(color="FFFFFF", bold=True)
            cell.alignment = Alignment(vertical="center")
        worksheet.column_dimensions["A"].width = 32
        worksheet.column_dimensions["B"].width = 20

    output.seek(0)
    return output


def create_student_roster_template():
    """Build a blank workbook for an administrator's approved student list."""
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        pd.DataFrame(columns=["Student ID", "Student name", "Email"]).to_excel(
            writer, sheet_name="Approved students", index=False
        )
        sheet = writer.book["Approved students"]
        sheet.freeze_panes = "A2"
        sheet.column_dimensions["A"].width = 22
        sheet.column_dimensions["B"].width = 32
        sheet.column_dimensions["C"].width = 36
        for cell in sheet[1]:
            cell.fill = PatternFill("solid", fgColor="0B2430")
            cell.font = Font(color="FFFFFF", bold=True)
            cell.alignment = Alignment(vertical="center")

    output.seek(0)
    return output
