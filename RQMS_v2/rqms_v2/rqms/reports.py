"""Reports: daily performance and monthly patient totals."""

from datetime import date, datetime, timedelta
from statistics import median

from rqms import clock, db
from rqms.queue import PRIORITIES, VISIT_COLUMNS, like_pattern, visit_json


def _minutes(start, end):
    start, end = clock.to_datetime(start), clock.to_datetime(end)
    if not start or not end or end < start:
        return None
    return (end - start).total_seconds() / 60


def _summary(values):
    values = [value for value in values if value is not None]
    if not values:
        return {"count": 0, "average": None, "median": None, "max": None}
    return {
        "count": len(values),
        "average": round(sum(values) / len(values), 1),
        "median": round(median(values), 1),
        "max": round(max(values), 1),
    }


def _group(rows, key):
    groups = {}
    for row in rows:
        groups.setdefault(row[key], []).append(row)
    return groups


def daily(day):
    start = datetime(day.year, day.month, day.day)
    end = start + timedelta(days=1)
    with db.transaction() as cur:
        rows = cur.all("SELECT " + VISIT_COLUMNS + " FROM v_visit_details WHERE visit_date = %s ORDER BY queue_no", (day,))
        sms_rows = cur.all(
            "SELECT status, COUNT(*) AS total FROM sms_outbox WHERE created_at >= %s AND created_at < %s GROUP BY status",
            (start, end),
        )
        released_today = cur.scalar(
            "SELECT COUNT(*) AS total FROM exam_results WHERE released_at >= %s AND released_at < %s",
            (start, end),
        )
        pending_release = cur.scalar(
            "SELECT COUNT(*) AS total FROM exam_results WHERE status = 'Ready for Release'"
        )

    waits = [_minutes(row["registered_at"], row["first_called_at"]) for row in rows]
    exam_times = [
        _minutes(row["serving_started_at"] or row["first_called_at"], row["completed_at"])
        for row in rows
        if row["status"] == "Completed"
    ]

    def breakdown(key):
        result = []
        for label, items in sorted(_group(rows, key).items(), key=lambda pair: -len(pair[1])):
            item_waits = _summary([_minutes(row["registered_at"], row["first_called_at"]) for row in items])
            result.append(
                {
                    "label": label,
                    "registered": len(items),
                    "completed": sum(1 for row in items if row["status"] == "Completed"),
                    "avgWaitMinutes": item_waits["average"],
                }
            )
        return result

    by_priority = []
    groups = _group(rows, "priority")
    for priority in PRIORITIES:
        items = groups.get(priority, [])
        by_priority.append(
            {
                "label": priority,
                "registered": len(items),
                "completed": sum(1 for row in items if row["status"] == "Completed"),
                "avgWaitMinutes": _summary([_minutes(r["registered_at"], r["first_called_at"]) for r in items])["average"],
            }
        )

    hours = [clock.to_datetime(row["registered_at"]).hour for row in rows]
    first_hour = min(hours + [7])
    last_hour = max(hours + [17])
    hourly = [{"hour": hour, "label": "{:02d}:00".format(hour), "count": hours.count(hour)} for hour in range(first_hour, last_hour + 1)]

    completed_rows = [row for row in rows if row["status"] == "Completed"]
    completed_rows.sort(key=lambda row: clock.to_datetime(row["completed_at"]), reverse=True)
    sms_counts = {row["status"]: int(row["total"]) for row in sms_rows}

    registered = len(rows)
    completed = len(completed_rows)
    return {
        "date": day.isoformat(),
        "summary": {
            "registered": registered,
            "completed": completed,
            "noShow": sum(1 for row in rows if row["status"] == "Skipped"),
            "cancelled": sum(1 for row in rows if row["status"] == "Cancelled"),
            "stillOpen": sum(1 for row in rows if row["status"] in ("Waiting", "On Hold", "Called", "Serving")),
            "emergencies": sum(1 for row in rows if row["priority"] == "Emergency"),
            "completionRate": round(completed / registered * 100, 1) if registered else None,
            "wait": _summary(waits),
            "examTime": _summary(exam_times),
            "resultsReleased": int(released_today or 0),
            "resultsAwaitingClaim": int(pending_release or 0),
            "smsSent": sms_counts.get("Sent", 0) + sms_counts.get("Simulated", 0),
            "smsFailed": sms_counts.get("Failed", 0),
            "smsPending": sms_counts.get("Queued", 0) + sms_counts.get("Sending", 0),
        },
        "byService": breakdown("service_name"),
        "byRoom": breakdown("room_name"),
        "byPriority": by_priority,
        "hourly": hourly,
        "recentCompleted": [visit_json(row) for row in completed_rows[:10]],
    }


MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def monthly(year, month, status=None, search=None):
    first = date(year, month, 1)
    after = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
    sql = "SELECT " + VISIT_COLUMNS + " FROM v_visit_details WHERE visit_date >= %s AND visit_date < %s"
    params = [first, after]
    if status:
        sql += " AND status = %s"
        params.append(status)
    if search:
        like = like_pattern(search)
        sql += (
            " AND (patient_name LIKE %s ESCAPE '!' OR queue_code LIKE %s ESCAPE '!'"
            " OR service_name LIKE %s ESCAPE '!' OR room_name LIKE %s ESCAPE '!')"
        )
        params.extend([like] * 4)
    sql += " ORDER BY registered_at DESC, visit_id DESC LIMIT 2000"
    with db.transaction() as cur:
        totals = cur.all(
            "SELECT report_year, report_month, total_visits, completed FROM v_monthly_totals "
            "ORDER BY report_year DESC, report_month DESC"
        )
        rows = cur.all(sql, params)
    monthly_totals = [
        {
            "year": int(row["report_year"]),
            "month": int(row["report_month"]),
            "label": "{} {}".format(MONTH_NAMES[int(row["report_month"]) - 1], int(row["report_year"])),
            "total": int(row["total_visits"]),
            "completed": int(row["completed"] or 0),
        }
        for row in totals
    ]
    selected_total = next(
        (item["total"] for item in monthly_totals if item["year"] == year and item["month"] == month), 0
    )
    now = clock.now()
    return {
        "year": year,
        "month": month,
        "label": "{} {}".format(MONTH_NAMES[month - 1], year),
        "total": selected_total,
        "shown": len(rows),
        "years": sorted({item["year"] for item in monthly_totals} | {year}, reverse=True),
        "monthlyTotals": monthly_totals,
        "records": [
            {
                "queueCode": visit["queueCode"],
                "patientName": visit["patientName"],
                "registeredAt": visit["registeredAt"],
                "serviceName": visit["serviceName"],
                "roomName": visit["roomName"],
                "priority": visit["priority"],
                "status": visit["status"],
                "waitedMinutes": visit["waitedMinutes"],
            }
            for visit in (visit_json(row, now) for row in rows)
        ],
    }
