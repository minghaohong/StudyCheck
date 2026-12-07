# -*- coding: utf-8 -*-
"""UI polish 20261205 (teacher side): calendar deadline display + template date filters.

No database needed: the deadline formatter is a pure function, the rest is
static assertions on the template and the shared teacher stylesheet.
"""
from pathlib import Path

from django.test import SimpleTestCase

from .library_admin import _format_calendar_deadline

BACKEND = Path(__file__).resolve().parents[1]


class CalendarDeadlineFormatTests(SimpleTestCase):
    def test_iso_with_microseconds_and_tz(self):
        self.assertEqual(
            _format_calendar_deadline("2026-12-07T08:42:39.048116+00:00"),
            "2026-12-07 08:42",
        )

    def test_iso_without_microseconds(self):
        self.assertEqual(
            _format_calendar_deadline("2026-12-07T08:42:39+00:00"),
            "2026-12-07 08:42",
        )

    def test_empty_and_invalid_pass_through(self):
        self.assertEqual(_format_calendar_deadline(""), "")
        self.assertEqual(_format_calendar_deadline(None), "")
        self.assertEqual(_format_calendar_deadline("not-a-date"), "not-a-date")

    def test_template_uses_date_filters_for_model_datetimes(self):
        tpl = (BACKEND / "templates" / "dashboard" / "teacher_library.html").read_text(encoding="utf-8")
        for snippet in (
            '{{ item.fixed_deadline|date:"Y-m-d H:i" }}',
            '{{ claim.start_at|date:"Y-m-d H:i" }}',
            '{{ claim.deadline_at|date:"Y-m-d H:i" }}',
            '{{ claim.claimed_at|date:"Y-m-d H:i" }}',
            '{{ req.requested_at|date:"Y-m-d H:i" }}',
            '{{ record.awarded_at|date:"Y-m-d H:i" }}',
        ):
            self.assertIn(snippet, tpl)
        for bare in (
            "{{ item.fixed_deadline }}",
            "{{ claim.start_at }}",
            "{{ claim.claimed_at }}",
            "{{ req.requested_at }}",
            "{{ record.awarded_at }}",
        ):
            self.assertNotIn(bare, tpl)

    def test_calendar_detail_still_renders_entry_deadline(self):
        # Entry deadlines come from the API as ISO strings; the view formats
        # them (see _format_calendar_deadline), so the template keeps the plain
        # variable and must not gain a second formatting pass.
        tpl = (BACKEND / "templates" / "dashboard" / "teacher_library.html").read_text(encoding="utf-8")
        self.assertIn("{{ entry.deadline_at }}", tpl)
        admin = (BACKEND / "dashboard" / "library_admin.py").read_text(encoding="utf-8")
        self.assertIn('_format_calendar_deadline(entry.get("deadline_at"))', admin)

    def test_teacher_css_overrides(self):
        # UI revert 20261206: only the nav layout survives; the calendar
        # colour/size rules were reverted to the 819d6c9 state.
        css = (BACKEND / "static" / "css" / "homework-web.css").read_text(encoding="utf-8")
        self.assertIn("UI 回滚 20261206", css)
        self.assertIn(".app-nav a,.nav-command{padding:6px 8px}", css)
        self.assertNotIn(".cal-day small", css)
        self.assertNotIn(".cal-weekday", css)
        self.assertNotIn("#7a3b00", css)
