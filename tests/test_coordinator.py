"""Test the Wilma data update coordinator."""
from datetime import date, datetime
from zoneinfo import ZoneInfo
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed
from wilhelmina import AuthenticationError, WilmaError

from custom_components.wilma.coordinator import WilmaCoordinator


async def test_coordinator_update(hass, mock_wilma_client):
    """Test successful coordinator update."""
    # Create coordinator
    coordinator = WilmaCoordinator(
        hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
    )

    # Test update
    data = await coordinator._async_update_data()

    # Verify results
    assert "messages" in data
    assert len(data["messages"]) == 3

    assert data["latest_message"]["id"] == 11
    assert data["latest_message"]["subject"] == "Test Message 11"
    assert data["unread_count"] == 2
    assert data["unread_count_by_student"]["!STUDENT1"] == 1
    assert data["unread_count_by_student"]["!STUDENT2"] == 1
    assert data["news"]["!STUDENT1"][0]["news_id"] == 101
    assert data["news"]["!STUDENT1"][0]["title"] == "Kid One latest bulletin"
    assert "Brand new" not in data["news"]["!STUDENT1"][0].get("content_markdown", "")
    assert "Line one for kid one." in data["news"]["!STUDENT1"][0].get("content_markdown", "")
    assert data["latest_bulletin_by_student"]["!STUDENT1"]["news_id"] == 101
    assert data["unread_bulletin_count_by_student"]["!STUDENT1"] == 2

    assert "last_update" in data

    # Verify client was initialized and called properly
    assert coordinator.client is not None
    mock_wilma_client.login.assert_called_once_with("testuser", "testpass")
    assert mock_wilma_client.get_messages.call_count == 2


async def test_coordinator_fires_new_bulletin_event_on_refresh(hass, mock_wilma_client):
        """Test new bulletin events are emitted when a new item appears."""
        coordinator = WilmaCoordinator(
                hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
        )

        await coordinator._async_update_data()

        events: list[dict] = []

        def _capture(event):
                events.append(event.data)

        hass.bus.async_listen("wilma_new_bulletin", _capture)

        from tests.conftest import MOCK_NEWS_PAGES

        original_news_page = MOCK_NEWS_PAGES["!STUDENT1"]

        try:
                MOCK_NEWS_PAGES["!STUDENT1"] = """
                <html>
                    <body>
                        <h2>Tänään</h2>
                        <ul>
                            <li><a href="/!STUDENT1/news/102">Kid One brand new bulletin</a></li>
                            <li><a href="/!STUDENT1/news/101">Kid One latest bulletin</a></li>
                        </ul>
                    </body>
                </html>
                """

                await coordinator._async_update_data()
                await hass.async_block_till_done()

                assert any(event.get("news_id") == 102 for event in events)
                assert any("Brand new bulletin body." in event.get("content_markdown", "") for event in events)
        finally:
                MOCK_NEWS_PAGES["!STUDENT1"] = original_news_page


async def test_coordinator_fires_new_message_event_with_content(hass, mock_wilma_client):
    """Test new message events include message content."""
    coordinator = WilmaCoordinator(
        hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
    )

    await coordinator._async_update_data()

    from tests.conftest import MockWilmaMessage

    student_messages = {
        "!STUDENT1": [
            MockWilmaMessage(
                3,
                "Brand new message",
                "Sender 3",
                "2023-01-04 12:00",
                True,
                "<p>Brand new message body.</p>",
            ),
            MockWilmaMessage(
                1,
                "Test Message 1",
                "Sender 1",
                "2023-01-02 12:00",
                True,
                "<p>Test content 1</p>",
            ),
            MockWilmaMessage(
                2,
                "Test Message 2",
                "Sender 2",
                "2023-01-01 12:00",
                False,
                "<p>Test content 2</p>",
            ),
        ],
        "!STUDENT2": [
            MockWilmaMessage(
                11,
                "Test Message 11",
                "Sender 11",
                "2023-01-03 12:00",
                True,
                "<p>Test content 11</p>",
            )
        ],
    }

    async def get_messages(**kwargs):
        return student_messages.get(mock_wilma_client.user_id, [])

    mock_wilma_client.get_messages.side_effect = get_messages
    events: list[dict] = []

    def _capture(event):
        events.append(event.data)

    hass.bus.async_listen("wilma_new_message", _capture)

    await coordinator._async_update_data()
    await hass.async_block_till_done()

    event = next(event for event in events if event.get("message_id") == 3)
    assert event["subject"] == "Brand new message"
    assert event["content_html"] == "<p>Brand new message body.</p>"
    assert event["content_markdown"] == "Markdown version of: <p>Brand new message body.</p>"
    assert event["content"] == event["content_markdown"]


async def test_coordinator_auth_error(hass):
    """Test authentication error handling in coordinator."""
    client = MagicMock()
    client.login = AsyncMock(side_effect=AuthenticationError("Auth failed"))

    with patch("custom_components.wilma.coordinator.WilmaClient", return_value=client):
        # Create coordinator
        coordinator = WilmaCoordinator(
            hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
        )

        # Test update with auth error
        with pytest.raises(UpdateFailed, match="Authentication failed"):
            await coordinator._async_update_data()

        # Verify client was cleared
        assert coordinator.client is None

        # Cancel the fast-retry timer so it does not linger after the test.
        await coordinator.async_close_client()


async def test_coordinator_wilma_error(hass):
    """Test general Wilma error handling in coordinator."""
    client = MagicMock()
    client.login = AsyncMock()
    client.get_messages = AsyncMock(side_effect=WilmaError("API Error"))

    with patch("custom_components.wilma.coordinator.WilmaClient", return_value=client):
        # Create coordinator
        coordinator = WilmaCoordinator(
            hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
        )

        # Test update with API error
        with pytest.raises(UpdateFailed, match="Error communicating with Wilma"):
            await coordinator._async_update_data()


async def test_coordinator_close(hass, mock_wilma_client):
    """Test the coordinator's close method."""
    # Create coordinator
    coordinator = WilmaCoordinator(
        hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
    )

    # Update to initialize client
    await coordinator._async_update_data()
    assert coordinator.client is not None

    # Close client
    await coordinator.async_close_client()

    # Verify client was closed and reset
    mock_wilma_client.close.assert_called_once()
    assert coordinator.client is None


async def test_coordinator_fetch_schedule_range_uses_requested_window(hass):
    """Test schedule range fetching covers the requested calendar window."""
    coordinator = WilmaCoordinator(
        hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
    )

    schedule_by_week = {
        date(2024, 5, 13): [
            {"id": "late", "date": "20.05.2024", "start_minutes": 600},
            {"id": "early", "date": "15.05.2024", "start_minutes": 480},
        ],
        date(2024, 5, 20): [
            {"id": "late", "date": "20.05.2024", "start_minutes": 600},
            {"id": "middle", "date": "17.05.2024", "start_minutes": 540},
        ],
    }

    async def _fetch_schedule(student_id, for_date):
        assert student_id == "!STUDENT1"
        return schedule_by_week[for_date]

    coordinator._fetch_schedule_for_student = AsyncMock(side_effect=_fetch_schedule)

    events = await coordinator.async_fetch_schedule_for_student_range(
        "!STUDENT1",
        datetime(2024, 5, 15, tzinfo=ZoneInfo("Europe/Helsinki")),
        datetime(2024, 5, 27, tzinfo=ZoneInfo("Europe/Helsinki")),
    )

    assert coordinator._fetch_schedule_for_student.await_args_list == [
        call("!STUDENT1", date(2024, 5, 13)),
        call("!STUDENT1", date(2024, 5, 20)),
    ]
    assert [event["id"] for event in events] == ["early", "middle", "late"]


async def test_coordinator_deduplicates_messages(hass, mock_wilma_client):
    """Test fetched messages are deduplicated by message id."""
    coordinator = WilmaCoordinator(
        hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
    )

    first = await coordinator._async_update_data()
    second = await coordinator._async_update_data()

    assert len(first["students"]["!STUDENT1"]) == 2
    assert len(second["students"]["!STUDENT1"]) == 2


async def test_coordinator_attendance_baseline_and_events(hass, mock_wilma_client):
    """Test attendance baseline is silent on first run, fires events on new marks, and survives reload."""
    coordinator = WilmaCoordinator(
        hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
    )

    attendance_events: list[dict] = []

    def _capture_attendance(event):
        attendance_events.append(event.data)

    hass.bus.async_listen("wilma_new_attendance_mark", _capture_attendance)

    mock_marks_initial = [
        {"_id": "02.09.2024|1|MA", "date": "02.09.2024", "lesson_hour": "1", "mark_type": "Poissaolo"},
    ]

    # First run (baseline)
    with patch.object(coordinator, "_fetch_attendance_for_student", AsyncMock(return_value=(mock_marks_initial, []))):
        data = await coordinator._async_update_data()
        await hass.async_block_till_done()

    # Initial baseline must be silent
    assert len(attendance_events) == 0
    assert len(data["attendance"]["!STUDENT1"]) == 1

    # Second run with a new attendance mark
    mock_marks_updated = [
        {"_id": "03.09.2024|2|EN", "date": "03.09.2024", "lesson_hour": "2", "mark_type": "Myöhästyminen"},
        {"_id": "02.09.2024|1|MA", "date": "02.09.2024", "lesson_hour": "1", "mark_type": "Poissaolo"},
    ]

    with patch.object(coordinator, "_fetch_attendance_for_student", AsyncMock(return_value=(mock_marks_updated, []))):
        await coordinator._async_update_data()
        await hass.async_block_till_done()

    # Only the new mark should fire an event (one per student in the mock client)
    assert len(attendance_events) == 2
    assert {e["student_id"] for e in attendance_events} == {"!STUDENT1", "!STUDENT2"}
    assert attendance_events[0]["mark"]["date"] == "03.09.2024"
    assert attendance_events[0]["mark"]["lesson_hour"] == "2"
    assert "_id" not in attendance_events[0]["mark"]

    # Third run: simulate restart (new coordinator loading same storage)
    new_coordinator = WilmaCoordinator(
        hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
    )
    assert new_coordinator.data is None

    attendance_events.clear()
    with patch.object(new_coordinator, "_fetch_attendance_for_student", AsyncMock(return_value=(mock_marks_updated, []))):
        data3 = await new_coordinator._async_update_data()
        await hass.async_block_till_done()

    # Zero events on restart!
    assert len(attendance_events) == 0
    assert len(data3["attendance"]["!STUDENT1"]) == 2

    # Fourth run: simulated fetch error (returns None, None)
    with patch.object(new_coordinator, "_fetch_attendance_for_student", AsyncMock(return_value=(None, None))):
        data4 = await new_coordinator._async_update_data()
        await hass.async_block_till_done()

    # Previous attendance preserved, baseline not wiped
    assert len(attendance_events) == 0
    assert len(data4["attendance"]["!STUDENT1"]) == 2

    # Fifth run after error recovery with same marks: still 0 events
    with patch.object(new_coordinator, "_fetch_attendance_for_student", AsyncMock(return_value=(mock_marks_updated, []))):
        await new_coordinator._async_update_data()
        await hass.async_block_till_done()

    assert len(attendance_events) == 0


async def test_coordinator_merges_students_across_cycles(hass, mock_wilma_client):
    """Test that students missing from one cycle are preserved in storage."""
    coordinator = WilmaCoordinator(
        hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
    )

    # Initial update discovers !STUDENT1 and !STUDENT2
    await coordinator._async_update_data()
    stored = await coordinator.store.async_load()
    assert "!STUDENT1" in stored["students"]
    assert "!STUDENT2" in stored["students"]

    # Next cycle discovery only discovers !STUDENT1 (e.g. temporary glitch)
    with patch.object(coordinator, "_discover_students", AsyncMock(return_value=[{"id": "!STUDENT1", "name": "Kid One"}])):
        await coordinator._async_update_data()

    # !STUDENT2 must NOT be deleted from storage
    stored_after = await coordinator.store.async_load()
    assert "!STUDENT1" in stored_after["students"]
    assert "!STUDENT2" in stored_after["students"]
    assert "!STUDENT2" in stored_after["news"]
    assert "!STUDENT2" in stored_after["attendance"]


async def test_coordinator_attendance_event_payload(hass, mock_wilma_client):
    """Test that wilma_new_attendance_mark payload contains entry_id, student_id and student_name."""
    coordinator = WilmaCoordinator(
        hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
    )
    # First cycle: silent baseline
    await coordinator._async_update_data()

    # Second cycle: new mark
    attendance_events = []
    hass.bus.async_listen("wilma_new_attendance_mark", lambda evt: attendance_events.append(evt.data))

    new_mark = {
        "_id": "att_new_123",
        "date": "20.10.2026",
        "day": "ti",
        "lesson_hour": 1,
        "subject_code": "MA",
        "mark_type": "Myöhästyminen",
        "teacher": "Opettaja",
    }
    side_effect = lambda sid: ([new_mark], []) if sid == "!STUDENT1" else ([], [])
    with patch.object(coordinator, "_fetch_attendance_for_student", AsyncMock(side_effect=side_effect)):
        await coordinator._async_update_data()
        await hass.async_block_till_done()

    assert len(attendance_events) == 1
    event = attendance_events[0]
    assert event["entry_id"] == "test_entry_id"
    assert event["student_id"] == "!STUDENT1"
    assert event["student_name"] == "Kid One"
    assert event["mark"]["mark_type"] == "Myöhästyminen"
    assert "_id" not in event["mark"]


async def test_coordinator_auth_retry(hass, mock_wilma_client):
    """Test that auth retry schedules _async_retry_refresh."""
    coordinator = WilmaCoordinator(
        hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
    )

    with patch.object(coordinator, "async_request_refresh", AsyncMock()) as mock_refresh:
        await coordinator._async_retry_refresh()
        mock_refresh.assert_called_once()

    # Test that transient auth error sets _retry_cancel with _async_retry_refresh
    with patch.object(coordinator, "_is_session_valid", AsyncMock(return_value=False)), \
         patch("custom_components.wilma.coordinator.WilmaClient") as mock_client_cls, \
         patch("custom_components.wilma.coordinator.async_call_later") as mock_call_later:
        client_inst = AsyncMock()
        client_inst.login.side_effect = AuthenticationError("Invalid password")
        mock_client_cls.return_value = client_inst

        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()

        mock_call_later.assert_called_once_with(hass, 60, coordinator._async_retry_refresh)


def test_coordinator_merge_news_preserves_body():
    """Test that _merge_news retains stored content_html and content_markdown."""
    existing = [
        {
            "news_id": 1,
            "title": "Old Title",
            "content_html": "<p>Body</p>",
            "content_markdown": "Body",
            "fetched_at": "2026-11-10T10:00:00",
        }
    ]
    fetched = [
        {
            "news_id": 1,
            "title": "Old Title",
            "date": "Tänään",
            "section": "Tänään",
            "url": "news/1",
        }
    ]

    merged, new_items = WilmaCoordinator._merge_news(existing, fetched)
    assert len(merged) == 1
    assert merged[0]["content_html"] == "<p>Body</p>"
    assert merged[0]["content_markdown"] == "Body"
    assert merged[0]["fetched_at"] == "2026-11-10T10:00:00"
    assert new_items == []


def test_coordinator_unwrap_safelinks():
    """Test Outlook SafeLinks unwrapper."""
    raw = "Check [site](https://eur03.safelinks.protection.outlook.com/?url=https%3A%2F%2Fwww.ebuf.org%2Ftest&data=123) for details."
    unwrapped = WilmaCoordinator._unwrap_safelinks(raw)
    assert "https://www.ebuf.org/test" in unwrapped
    assert "safelinks.protection.outlook.com" not in unwrapped


ATTENDANCE_VIEW_HTML = """
<table>
  <tr><th colspan="2">Date</th><th>8</th><th>9</th><th>10</th></tr>
  <tr>
    <td>Wed</td><td>28.10.2026</td>
    <td class="event at-tp32" title="Teacher's comment (Please visit the homepage of Wilma); For information:&#13;&#10;Please bring a plastic bag tomorrow. /Teacher One">TO</td>
    <td class="event at-tp1" title="MA; Late /Teacher Two">TT</td>
    <td class="event at-tp32" title="ET01; Teacher's comment (Please visit the homepage of Wilma) /Teacher One">TO</td>
  </tr>
</table>
<table>
  <tr><td class="at-tp32"></td><td>Please visit the homepage of Wilma</td></tr>
  <tr><td class="at-tp1"></td><td>Late</td></tr>
</table>
"""


def test_parse_attendance_view_keeps_teacher_note_text():
    """Teacher's note text from the cell title is kept, not replaced by the legend label."""
    marks = WilmaCoordinator._parse_attendance_view_html(ATTENDANCE_VIEW_HTML)
    by_hour = {mark["lesson_hour"]: mark for mark in marks}

    note_mark = by_hour["8"]
    assert note_mark["mark_type"] == "Please visit the homepage of Wilma"
    assert note_mark["note"] == "For information:\nPlease bring a plastic bag tomorrow."
    assert note_mark["teacher"] == "Teacher One"

    # A plain mark only repeats its type name, and a "Type (label)" title is not a note
    assert by_hour["9"]["mark_type"] == "Late"
    assert by_hour["9"]["note"] == ""
    assert by_hour["10"]["note"] == ""


COOKIE_NOTICE_HTML = """
<table class="cookie-policy-table">
  <tr><th>Cookie name</th><th>Provider</th><th>Purpose</th><th>Duration</th></tr>
  <tr><td>Wilma2SID</td><td>Wilma</td><td>Keeps the user signed in.</td><td>Session</td></tr>
  <tr><td>Wilma2LangID</td><td>Wilma</td><td>Remembers the language.</td><td>30 days</td></tr>
</table>
"""

UNEXPLAINED_MARKS_HTML = """
<main>
  <table>
    <tr><th>Date</th><th>Lesson</th><th>Mark</th><th>Teacher</th></tr>
    <tr><td>1.12.2026</td><td>8</td><td>Unexplained absence</td><td>Teacher One</td></tr>
    <tr><td>2.12.2026</td><td>9</td><td>Unexplained absence</td><td>Teacher Two</td></tr>
  </table>
</main>
"""


def test_parse_attendance_unexplained_ignores_cookie_notice():
    """With nothing to explain, the cookie notice is the only table and is not a list of marks."""
    html = f"<main><h3>Why is this page empty?</h3></main>{COOKIE_NOTICE_HTML}"
    assert WilmaCoordinator._parse_attendance_unexplained_html(html) == []


def test_parse_attendance_unexplained_returns_marks():
    """Marks are returned whether or not the page also has a cookie notice."""
    marks = WilmaCoordinator._parse_attendance_unexplained_html(
        UNEXPLAINED_MARKS_HTML + COOKIE_NOTICE_HTML
    )
    assert [mark["Date"] for mark in marks] == ["1.12.2026", "2.12.2026"]
    assert marks == WilmaCoordinator._parse_attendance_unexplained_html(UNEXPLAINED_MARKS_HTML)


EXAMS_CALENDAR_HTML = """
<html><body><main id="main-content">
  <div class="table-responsive margin-bottom">
    <table class="table table-grey">
      <tr>
        <td class="col-lg-3 col-md-3"><strong>Ma 9.11.2026</strong></td>
        <td>
            Chapters 1-3 :
            MA1
          : Mathematics 1
        </td>
      </tr>
      <tr>
        <th class="col-lg-3 col-md-3">Opettaja</th>
        <td><a href="/!STUDENT1/profiles/teachers/1" class="ope profile-link">TEA (Teacher One)</a>,
            <a href="/!STUDENT1/profiles/teachers/2" class="ope profile-link">TEB (Teacher Two)</a></td>
      </tr>
    </table>
  </div>
  <div class="table-responsive margin-bottom">
    <table class="table table-grey">
      <tr>
        <td class="col-lg-3 col-md-3"><strong>Ti 3.11.2026</strong></td>
        <td>
            KOE: unit 4 :
            EN2
          : EN2
        </td>
      </tr>
      <tr>
        <th class="col-lg-3 col-md-3">Kokeen lisätiedot</th>
        <td>Bring a dictionary.</td>
      </tr>
    </table>
  </div>
</main></body></html>
"""


def test_parse_exams_html():
    """Test parsing of the /exams/calendar page."""
    exams = WilmaCoordinator._parse_exams_html(EXAMS_CALENDAR_HTML, "!STUDENT1", "Student One")

    assert [exam["date"] for exam in exams] == ["2026-11-03", "2026-11-09"]

    english, maths = exams
    assert english["course_code"] == "EN2"
    assert english["topic"] == "KOE: unit 4"
    assert english["info"] == "Bring a dictionary."
    assert english["teachers"] == []

    assert maths["id"] == "2026-11-09_MA1"
    assert maths["subject"] == "Mathematics 1"
    assert maths["course_code"] == "MA1"
    assert maths["topic"] == "Chapters 1-3"
    assert maths["teachers"] == ["TEA (Teacher One)", "TEB (Teacher Two)"]
    assert maths["student_id"] == "!STUDENT1"
    assert maths["web_url"] == "/!STUDENT1/exams/calendar"

    exams_with_server = WilmaCoordinator._parse_exams_html(
        EXAMS_CALENDAR_HTML, "!STUDENT1", "Student One", server_url="https://test.inschool.fi"
    )
    assert exams_with_server[1]["web_url"] == "https://test.inschool.fi/!STUDENT1/exams/calendar"


def test_parse_exams_html_without_exams():
    """Test that a page without exam tables yields no exams."""
    assert WilmaCoordinator._parse_exams_html("<main></main>", "!STUDENT1", "Student One") == []


class _StatusResponse:
    def __init__(self, status: int, html: str = "") -> None:
        self.status = status
        self._html = html

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def text(self):
        return self._html


def _client_returning(status: int, html: str = "") -> MagicMock:
    session = MagicMock()
    session.get = MagicMock(return_value=_StatusResponse(status, html))
    client = MagicMock()
    client._sid = "sid"
    client._ensure_session = AsyncMock(return_value=session)
    client.login = AsyncMock()
    client.close = AsyncMock()
    return client


SCHEDULE_HTML = (
    '<script>var eventsJSON = {"Events": [{"Id": 1, "Date": "09.11.2026", '
    '"Start": 480, "End": 525, "Text": {"0": "MA1"}}]};</script>'
)


async def test_schedule_fetch_relogins_when_session_invalidated(hass):
    """A 403 (session replaced by another login) triggers one re-login and retry."""
    coordinator = WilmaCoordinator(
        hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
    )
    stale = _client_returning(403)
    fresh = _client_returning(200, SCHEDULE_HTML)
    coordinator.client = stale

    with patch("custom_components.wilma.coordinator.WilmaClient", return_value=fresh):
        events = await coordinator._fetch_schedule_for_student("!STUDENT1", date(2026, 11, 9))

    assert [event["subject"] for event in events] == ["MA1"]
    stale.close.assert_awaited_once()
    fresh.login.assert_awaited_once_with("testuser", "testpass")
    assert coordinator.client is fresh


async def test_schedule_fetch_logs_in_when_client_missing(hass):
    """Calendar range queries work even if the client was dropped between refreshes."""
    coordinator = WilmaCoordinator(
        hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
    )
    fresh = _client_returning(200, SCHEDULE_HTML)

    with patch("custom_components.wilma.coordinator.WilmaClient", return_value=fresh):
        events = await coordinator._fetch_schedule_for_student("!STUDENT1")

    assert len(events) == 1
    assert coordinator.client is fresh


async def test_schedule_fetch_gives_up_after_one_retry(hass):
    """If the renewed session is rejected too, return no events instead of looping."""
    coordinator = WilmaCoordinator(
        hass, "https://test.inschool.fi", "testuser", "testpass", "test_entry_id"
    )
    coordinator.client = _client_returning(403)
    fresh = _client_returning(403)

    with patch("custom_components.wilma.coordinator.WilmaClient", return_value=fresh):
        events = await coordinator._fetch_schedule_for_student("!STUDENT1")

    assert events == []
    fresh.login.assert_awaited_once()


def test_parse_news_html_extracts_real_title_instead_of_read_more():
    """Verify that 'Läs hela notisen' or 'Lue koko tiedote' link anchors are replaced by container heading."""
    html = """
    <div class="panel">
        <div class="margin-bottom well">
            <h3>Aktuellt på EBUF</h3>
            <span class="horizontal-link-container small">
                <a href="/!04302772/news/32832">Läs hela notisen</a>
            </span>
        </div>
    </div>
    """
    items = WilmaCoordinator._parse_news_html(
        html, "!04302772", "Castalia", server_url="https://espoo.inschool.fi", language=2
    )
    assert len(items) == 1
    assert items[0]["news_id"] == 32832
    assert items[0]["title"] == "Aktuellt på EBUF"
    assert items[0]["web_url"] == "https://espoo.inschool.fi/!04302772/news/32832?langid=2"


def test_merge_news_recovers_title_from_generic_read_more():
    """Verify that existing news with 'Läs hela notisen' recover their actual headline from markdown/date."""
    existing = [
        {
            "news_id": 32832,
            "title": "Läs hela notisen",
            "date": "Aktuellt på EBUF",
            "content_markdown": "## Aktuellt på EBUF\nHär kommer information...",
            "web_url": "https://espoo.inschool.fi/!04302772/news/32832",
        }
    ]
    merged, new = WilmaCoordinator._merge_news(
        existing, [], server_url="https://espoo.inschool.fi", language=2
    )
    assert len(merged) == 1
    assert merged[0]["title"] == "Aktuellt på EBUF"
    assert merged[0]["web_url"] == "https://espoo.inschool.fi/!04302772/news/32832?langid=2"


