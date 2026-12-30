from datetime import UTC, datetime, timedelta

import boto3
from botocore.stub import Stubber
from sqlalchemy import select

from app.models import EmailOutbox, Ticket
from app.services.emails import SesMailer
from app.worker import auto_close, deliver_emails
from tests.conftest import make_settings
from tests.test_notifications import inbox
from tests.test_tickets import PROBLEM, category_id, move, open_ticket


class RecordingMailer:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[str, str]] = []
        self.fail = fail

    async def send(self, to: str, subject: str, text: str, html: str) -> None:
        if self.fail:
            raise ConnectionError("smtp down")
        self.sent.append((to, subject))


async def test_emails_are_sent_once(actors, db):
    await open_ticket(actors, body=PROBLEM)
    mailer = RecordingMailer()
    now = datetime.now(UTC)
    async with db() as session:
        assert await deliver_emails(session, mailer, now) == 2
    async with db() as session:
        assert await deliver_emails(session, mailer, now) == 0
    assert sorted(to for to, _ in mailer.sent) == [
        "ada.admin@example.dev",
        "cole.contributor@example.dev",
    ]


async def test_subjects_are_one_line(actors, db):
    """An email header can't contain a line break: the email was retried, then dropped."""
    async with db() as session:
        session.add(
            EmailOutbox(to_address="uma@example.dev", subject="Two\nlines", text_body="t",
                        html_body="<p>t</p>", kind="status")
        )  # fmt: skip
        await session.commit()
        mailer = RecordingMailer()
        assert await deliver_emails(session, mailer, datetime.now(UTC)) == 1
    assert mailer.sent == [("uma@example.dev", "Two lines")]


async def test_failed_emails_back_off(actors, db):
    await open_ticket(actors, body=PROBLEM)
    now = datetime.now(UTC)
    async with db() as session:
        assert await deliver_emails(session, RecordingMailer(fail=True), now) == 0
    async with db() as session:
        rows = (await session.scalars(select(EmailOutbox))).all()
        assert all(r.attempts == 1 and "smtp down" in r.last_error for r in rows)
        assert all(r.next_attempt_at > now for r in rows)
    ok = RecordingMailer()
    async with db() as session:  # not due yet
        assert await deliver_emails(session, ok, now + timedelta(seconds=30)) == 0
    async with db() as session:  # retried after the back-off
        assert await deliver_emails(session, ok, now + timedelta(minutes=3)) == 2


async def test_ses_mailer_calls_sesv2():
    """SES is mocked: botocore's Stubber checks the exact request, nothing reaches AWS."""
    client = boto3.client(
        "sesv2", region_name="eu-west-1", aws_access_key_id="x", aws_secret_access_key="x"
    )
    settings = make_settings(email_from="DevOps Portal <portal@example.com>")
    with Stubber(client) as stub:
        stub.add_response(
            "send_email",
            {"MessageId": "m-1"},
            {
                "FromEmailAddress": "DevOps Portal <portal@example.com>",
                "Destination": {"ToAddresses": ["uma@example.com"]},
                "Content": {
                    "Simple": {
                        "Subject": {"Data": "Hello", "Charset": "UTF-8"},
                        "Body": {
                            "Text": {"Data": "text", "Charset": "UTF-8"},
                            "Html": {"Data": "<p>html</p>", "Charset": "UTF-8"},
                        },
                    }
                },
            },
        )
        await SesMailer(settings, client=client).send(
            "uma@example.com", "Hello", "text", "<p>html</p>"
        )
        stub.assert_no_pending_responses()


async def test_resolved_tickets_close_themselves(actors, db):
    t = await open_ticket(actors)
    await move(actors, "contributor", t["key"], "resolved",
               resolution_category_id=await category_id(actors), root_cause="x")  # fmt: skip
    settings = make_settings(auto_close_days=7)
    async with db() as session:
        assert await auto_close(session, settings, datetime.now(UTC) + timedelta(days=6)) == 0
    async with db() as session:
        assert await auto_close(session, settings, datetime.now(UTC) + timedelta(days=8)) == 1
    async with db() as session:
        ticket = await session.scalar(select(Ticket).where(Ticket.id == t["id"]))
        assert ticket.status == "closed" and ticket.closed_at is not None
    assert (await inbox(actors, "user"))["items"][0]["title"] == f"{t['key']} was closed"
