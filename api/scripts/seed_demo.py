"""Fill the portal with a realistic demo dataset for the dashboard.

    cd api && uv run python -m scripts.seed_demo            # local, against localhost:5433
    docker compose exec api python -m scripts.seed_demo     # inside the compose stack

Options: --days 90 (history length), --per-day 5 (weekday average), --seed 7, --remove (only
delete the demo tickets). Demo tickets are marked with `"_demo": true` in their fields; a run
replaces the previous demo tickets and leaves every other ticket alone. It refuses to run when
PORTAL_ENV=production.

Each ticket is played forward through the real workflow (first response, triage, waiting on the
requester, resolve with category + root cause, reopen, close or auto-close) and gets the same
timeline events, SLA timestamps and comments the app would have written. Tickets whose next step
lies in the future stay open in their current state. No notifications or emails are created.
"""

import argparse
import asyncio
import math
import random
import sys
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import make_engine, make_sessionmaker
from app.models import (
    Comment,
    FormVersion,
    ResolutionCategory,
    Service,
    SlaPolicy,
    Ticket,
    TicketEvent,
    TicketType,
    User,
)
from app.services import sla
from app.services.users import team_id_for

TEAMS_AND_SERVICES = {
    "Payments": ["payments-gateway", "checkout-api", "ledger-db"],
    "Data": ["data-pipeline", "warehouse"],
    "Mobile": ["mobile-backend"],
    "Web": ["web-frontend"],
    "Search": ["search-indexer"],
    "Platform": ["auth-service", "ci-runners"],
}
# (oid, name, team, role). The dev personas come first so the sign-in picker sees demo data.
PEOPLE = [
    ("dev-admin", "Ada Admin", "Platform", "admin"),
    ("dev-contributor", "Cole Contributor", "DevOps", "contributor"),
    ("dev-user-payments", "Uma User", "Payments", "user"),
    ("dev-user-data", "Dan Data", "Data", "user"),
    ("demo-ops-priya", "Priya Natarajan", "DevOps", "contributor"),
    ("demo-ops-marco", "Marco Bianchi", "DevOps", "contributor"),
    ("demo-ops-lena", "Lena Fischer", "DevOps", "contributor"),
    ("demo-req-omar", "Omar Haddad", "Payments", "user"),
    ("demo-req-sofia", "Sofia Lindqvist", "Data", "user"),
    ("demo-req-kenji", "Kenji Watanabe", "Mobile", "user"),
    ("demo-req-amara", "Amara Okafor", "Web", "user"),
    ("demo-req-tom", "Tom Becker", "Web", "user"),
    ("demo-req-ines", "Ines Duarte", "Search", "user"),
    ("demo-req-raj", "Raj Mehta", "Platform", "user"),
]
OPS_WEIGHTS = {
    "Cole Contributor": 3,
    "Priya Natarajan": 4,
    "Marco Bianchi": 3,
    "Lena Fischer": 2,
    "Ada Admin": 1,
}
TEAM_WEIGHTS = {"Payments": 5, "Data": 4, "Mobile": 2, "Web": 3, "Search": 1, "Platform": 2}
TYPE_WEIGHTS = {"problem": 45, "bug": 25, "feature": 18, "new-service": 12}
PRIORITY_WEIGHTS = {
    "problem": {"P1": 10, "P2": 30, "P3": 45, "P4": 15},
    "bug": {"P1": 3, "P2": 22, "P3": 55, "P4": 20},
    "feature": {"P2": 5, "P3": 45, "P4": 50},
    "new-service": {"P2": 15, "P3": 60, "P4": 25},
}
# median minutes to the first response, and median hours of work to resolve
RESPONSE_MEDIAN_MIN = {"P1": 7, "P2": 35, "P3": 110, "P4": 420}
WORK_MEDIAN_H = {"P1": 1.5, "P2": 9, "P3": 26, "P4": 80}
TYPE_WORK_FACTOR = {"problem": 1.0, "bug": 1.3, "feature": 2.5, "new-service": 2.0}

TITLES = {
    "problem": [
        "{svc} returns 502s in production",
        "{svc} pods keep restarting",
        "Deploy of {svc} stuck in Argo CD",
        "{svc} latency spiked after the last release",
        "Can't reach {svc} from staging",
        "{svc} pipeline fails at the integration step",
        "Disk almost full on {svc} nodes",
        "Certificate for {svc} expires soon",
    ],
    "bug": [
        "Helm chart for {svc} ignores resource limits",
        "{svc} alerts fire twice",
        "Wrong image tag deployed for {svc}",
        "{svc} dashboard shows no data after midnight",
        "Rollback of {svc} leaves old config behind",
    ],
    "feature": [
        "Preview environments for {svc} pull requests",
        "Canary deploys for {svc}",
        "Autoscaling on queue depth for {svc}",
        "Read-only DB access for the {team} team",
        "Slack alerts for {svc} deploys",
    ],
    "new-service": [
        "New service: {team_lower}-notifications",
        "New service: {team_lower}-reporting",
        "New service: {team_lower}-scheduler",
        "New worker for {svc}",
    ],
}
# (resolution category, root cause) per type
CAUSES = {
    "problem": [
        ("Fixed", "Pods were OOM-killed after the memory limit was lowered; limit restored."),
        ("Fixed", "A bad config map rolled out with the release; rolled back."),
        ("Configuration change", "Ingress timeout too short for large uploads."),
        ("Configuration change", "HPA max replicas too low for peak traffic."),
        ("Third-party issue", "Upstream provider outage; recovered on their side."),
        ("Workaround provided", "Node pool out of capacity; moved the workload to another pool."),
        ("Could not reproduce", "Went away on its own; no errors in logs or metrics."),
    ],
    "bug": [
        ("Fixed", "Chart template used the wrong values key for resources."),
        ("Fixed", "Alert rule matched two label sets; deduplicated."),
        ("Configuration change", "Pipeline pinned to a stale base image tag."),
        ("Won't do", "Works as designed; documented the behaviour."),
    ],
    "feature": [
        ("Delivered", "Shipped and documented in the platform guide."),
        ("Delivered", "Added to the shared pipeline library."),
        ("Guidance given", "Already possible with existing settings; explained how."),
        ("Won't do", "Out of scope for the platform this quarter."),
    ],
    "new-service": [
        ("Delivered", "Repo, pipeline, namespace and database created."),
        ("Delivered", "Service scaffolded from the standard template."),
    ],
}
# services that misbehave more often: they show up in "top problems"
NOISY = {"ci-runners": 3, "checkout-api": 2, "data-pipeline": 2}
RECURRING = {
    "ci-runners": ("Configuration change", "Runner pool ran out of disk; cache cleanup added."),
    "checkout-api": ("Fixed", "Connection pool exhausted under load; pool size raised."),
    "data-pipeline": ("Fixed", "Nightly job OOM after input growth; memory raised."),
}
FIELDS = {
    "problem": lambda rng: {
        "environment": rng.choice(["production", "production", "staging", "dev"]),
        "impact": rng.choice(["blocked", "degraded", "degraded", "minor"]),
    },
    "bug": lambda rng: {
        "environment": rng.choice(["production", "staging"]),
        "steps": "1. Deploy the service\n2. Watch the dashboard",
    },
    "feature": lambda rng: {"problem": "Doing this by hand takes too long."},
    "new-service": lambda rng: {
        "service_name": f"svc-{rng.randint(100, 999)}",
        "purpose": "See the title.",
    },
}


def weighted[K](rng: random.Random, weights: dict[K, int]) -> K:
    return rng.choices(list(weights), weights=list(weights.values()))[0]


def lognormal(rng: random.Random, median: float, sigma: float = 0.9) -> float:
    return median * math.exp(rng.gauss(0, sigma))


@dataclass
class Step:
    at: datetime
    kind: str  # status | assigned | comment | root_cause
    actor: User | None
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Life:
    status: str = "new"
    assignee: User | None = None
    first_response_at: datetime | None = None
    resolved_at: datetime | None = None
    closed_at: datetime | None = None
    category: str | None = None
    root_cause: str | None = None
    paused_at: datetime | None = None
    paused_seconds: int = 0
    steps: list[Step] = field(default_factory=list)


class Simulator:
    def __init__(self, rng: random.Random, now: datetime, ops: list[User]) -> None:
        self.rng = rng
        self.now = now
        self.ops = ops

    def play(
        self, created: datetime, type_key: str, prio: str, service: str, requester: User
    ) -> Life:
        rng, life = self.rng, Life()

        def move(at: datetime, to: str, actor: User | None, **extra: Any) -> bool:
            if at > self.now:
                return False
            life.steps.append(Step(at, "status", actor, {"from": life.status, "to": to, **extra}))
            if life.status == "waiting_on_user":
                life.paused_seconds += int((at - life.paused_at).total_seconds())  # type: ignore[operator]
                life.paused_at = None
            if to == "waiting_on_user":
                life.paused_at = at
            life.status = to
            return True

        t = created + timedelta(
            minutes=lognormal(rng, RESPONSE_MEDIAN_MIN[prio], 1.3 if prio == "P4" else 0.9)
        )
        if t > self.now:
            return life
        owner = rng.choices(self.ops, weights=[OPS_WEIGHTS[u.display_name] for u in self.ops])[0]
        life.first_response_at = t
        roll = rng.random()
        if roll < 0.05:
            move(t, "rejected", owner)
            life.steps.append(
                Step(t, "comment", owner, {"body": "Not something the DevOps team handles."})
            )
            return life
        if roll < 0.08:
            move(t, "duplicate", owner, duplicate_of="an earlier ticket")
            return life

        life.assignee = owner
        life.steps.append(Step(t, "assigned", owner, {"from": None, "to": owner.display_name}))
        life.steps.append(Step(t, "comment", owner, {"body": "Thanks, looking into it."}))
        parked = type_key in ("feature", "new-service") and rng.random() < 0.5
        if parked or rng.random() < 0.4:
            move(t, "triaged", owner)
            # feature work waits for a slot in the plan; the rest is picked up soon
            wait_h = lognormal(rng, 24 * 9) if parked else lognormal(rng, WORK_MEDIAN_H[prio] / 6)
            t += timedelta(hours=wait_h)
            if not move(t, "in_progress", owner):
                return life
        else:
            move(t, "in_progress", owner)

        work = timedelta(hours=lognormal(rng, WORK_MEDIAN_H[prio] * TYPE_WORK_FACTOR[type_key]))
        for attempt in range(2):
            if rng.random() < 0.25:
                ask = t + work * rng.uniform(0.1, 0.5)
                if not move(ask, "waiting_on_user", owner):
                    return life
                life.steps.append(
                    Step(ask, "comment", owner, {"body": "Can you share the failing build link?"})
                )
                if rng.random() < 0.1:  # the requester never answers
                    return life
                reply = ask + timedelta(hours=lognormal(rng, 10, 1.2))
                if reply > self.now:
                    return life
                life.steps.append(Step(reply, "comment", requester, {"body": "Here it is."}))
                move(reply, "in_progress", requester, auto="requester replied")
                work += reply - ask
            t += work
            category, cause = rng.choice(CAUSES[type_key])
            if service in RECURRING and type_key in ("problem", "bug") and rng.random() < 0.5:
                category, cause = RECURRING[service]
            if not move(t, "resolved", owner, category=category):
                return life
            life.steps.append(Step(t, "root_cause", owner, {"text": cause}))
            life.resolved_at, life.category, life.root_cause = t, category, cause
            if attempt == 0 and rng.random() < 0.07:  # "still broken"
                t += timedelta(hours=rng.uniform(4, 40))
                if t > self.now:
                    break
                life.steps.append(Step(t, "comment", requester, {"body": "Still happening."}))
                move(t, "in_progress", requester, reopened=True)
                life.resolved_at = life.category = life.root_cause = None
                work = timedelta(hours=lognormal(rng, WORK_MEDIAN_H[prio]))
                continue
            break

        if life.status == "resolved":
            assert life.resolved_at is not None
            if rng.random() < 0.6:
                at, actor, extra = (
                    life.resolved_at + timedelta(hours=rng.uniform(2, 72)),
                    requester,
                    {},
                )
            else:
                at, actor, extra = (
                    life.resolved_at + timedelta(days=7),
                    None,
                    {"auto": "auto-close"},
                )
            if move(at, "closed", actor, **extra):
                life.closed_at = at
        return life


async def remove_demo(session: AsyncSession) -> int:
    result = await session.execute(delete(Ticket).where(Ticket.fields.has_key("_demo")))
    return result.rowcount or 0


async def upsert_people(session: AsyncSession) -> dict[str, User]:
    out = {}
    for oid, name, team, role in PEOPLE:
        user = await session.scalar(select(User).where(User.entra_oid == oid))
        team_id = await team_id_for(session, team)
        if user is None:
            email = name.lower().replace(" ", ".") + "@example.dev"
            user = User(
                id=uuid.uuid4(),
                entra_oid=oid,
                email=email,
                display_name=name,
                role=role,
                team_id=team_id,
            )
            session.add(user)
        elif oid.startswith("demo-"):
            user.role, user.team_id = role, team_id
        out[name] = user
    await session.flush()
    return out


async def seed(session: AsyncSession, days: int, per_day: float, rng: random.Random) -> int:
    now = datetime.now(UTC).replace(microsecond=0)
    people = await upsert_people(session)
    services: dict[str, Service] = {}
    for team, names in TEAMS_AND_SERVICES.items():
        team_id = await team_id_for(session, team)
        for name in names:
            svc = await session.scalar(select(Service).where(Service.name == name))
            if svc is None:
                svc = Service(id=uuid.uuid4(), name=name, owner_team_id=team_id)
                session.add(svc)
            services[name] = svc
    await session.flush()

    types = {t.key: t for t in await session.scalars(select(TicketType))}
    forms: dict[uuid.UUID, uuid.UUID] = {}
    for f in await session.scalars(select(FormVersion).order_by(FormVersion.version)):
        forms[f.ticket_type_id] = f.id  # latest version wins
    cats = {c.name: c for c in await session.scalars(select(ResolutionCategory))}
    policies = {p.priority: p for p in (await session.scalars(select(SlaPolicy))).unique()}
    ops = [people[n] for n in OPS_WEIGHTS]
    requesters: dict[str, list[User]] = {}
    for _oid, name, team, role in PEOPLE:
        if role == "user":
            requesters.setdefault(team, []).append(people[name])
    sim = Simulator(rng, now, ops)

    count = 0
    start_day = (now - timedelta(days=days)).date()
    for offset in range(days + 1):
        day = start_day + timedelta(days=offset)
        weekend = day.weekday() >= 5
        mean = (0.25 if weekend else 1.0) * per_day * (0.8 + 0.4 * offset / max(days, 1))
        for _ in range(_poisson(rng, mean)):
            created = datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(
                hours=rng.triangular(6, 20, 10), minutes=rng.uniform(0, 59)
            )
            if created > now:
                continue
            team = weighted(rng, TEAM_WEIGHTS)
            type_key = weighted(rng, TYPE_WEIGHTS)
            if type_key not in types:
                continue
            prio = weighted(rng, PRIORITY_WEIGHTS[type_key])
            pool = list(TEAMS_AND_SERVICES[team])
            if type_key in ("problem", "bug"):
                pool += ["ci-runners", "auth-service"]  # shared platform pieces break too
            service = rng.choices(pool, weights=[NOISY.get(s, 1) for s in pool])[0]
            requester = rng.choice(requesters[team])
            title = rng.choice(TITLES[type_key]).format(
                svc=service, team=team, team_lower=team.lower()
            )
            life = sim.play(created, type_key, prio, service, requester)
            await _write(
                session, life, now, types[type_key], forms, cats, policies, services[service],
                requester, title, prio, created, rng,
            )  # fmt: skip
            count += 1
    return count


def _poisson(rng: random.Random, mean: float) -> int:
    limit, k, p = math.exp(-mean), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


async def _write(
    session: AsyncSession,
    life: Life,
    now: datetime,
    ticket_type: TicketType,
    forms: dict[uuid.UUID, uuid.UUID],
    cats: dict[str, ResolutionCategory],
    policies: dict[str, SlaPolicy],
    service: Service,
    requester: User,
    title: str,
    prio: str,
    created: datetime,
    rng: random.Random,
) -> None:
    updated = life.steps[-1].at if life.steps else created
    ticket = Ticket(
        id=uuid.uuid4(),
        ticket_type_id=ticket_type.id,
        form_version_id=forms[ticket_type.id],
        title=title,
        description="Demo ticket generated by scripts/seed_demo.py.",
        fields={**FIELDS[ticket_type.key](rng), "_demo": True},
        status=life.status,
        priority=prio,
        requester_id=requester.id,
        team_id=requester.team_id,
        service_id=service.id,
        assignee_id=life.assignee.id if life.assignee else None,
        created_at=created,
        updated_at=updated,
        first_response_at=life.first_response_at,
        resolved_at=life.resolved_at,
        closed_at=life.closed_at,
        resolution_category_id=cats[life.category].id if life.category in cats else None,
        root_cause=life.root_cause,
        sla_paused_at=life.paused_at,
        sla_paused_seconds=life.paused_seconds,
    )
    policy = policies.get(prio)
    if policy is not None:
        shift = timedelta(seconds=life.paused_seconds)
        ticket.response_due_at = created + timedelta(minutes=policy.response_minutes) + shift
        ticket.resolution_due_at = created + timedelta(minutes=policy.resolution_minutes) + shift
    # mark alerts as already sent, so the worker doesn't send a burst of old SLA alerts
    for which in ("response", "resolution"):
        clock = sla.clock(ticket, which, now)  # type: ignore[arg-type]
        if clock and clock.state in ("warning", "breached"):
            setattr(ticket, f"{which}_warned_at", clock.warn_at)
        if clock and clock.state == "breached":
            setattr(ticket, f"{which}_breached_at", clock.due_at)
    session.add(ticket)
    await session.flush()  # comments have no ORM link to the ticket, so insert it first
    session.add(
        TicketEvent(
            ticket_id=ticket.id,
            actor_id=requester.id,
            type="created",
            data={"type": ticket_type.name, "priority": prio},
            created_at=created,
        )
    )
    for step in life.steps:
        actor_id = step.actor.id if step.actor else None
        if step.kind == "comment":
            session.add(
                Comment(
                    ticket_id=ticket.id, author_id=actor_id, body=step.data["body"],
                    created_at=step.at,
                )
            )  # fmt: skip
            continue
        event_type = {"status": "status_changed", "assigned": "assigned"}.get(step.kind, step.kind)
        session.add(
            TicketEvent(
                ticket_id=ticket.id,
                actor_id=actor_id,
                type=event_type,
                data=step.data,
                internal=step.kind == "root_cause",
                created_at=step.at,
            )
        )


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--per-day", type=float, default=5.0)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--remove", action="store_true", help="only delete the demo tickets")
    args = parser.parse_args()

    settings = get_settings()
    if settings.env == "production":
        sys.exit("refusing to seed demo data with PORTAL_ENV=production")
    engine = make_engine(settings.database_url)
    async with make_sessionmaker(engine)() as session:
        removed = await remove_demo(session)
        created = 0
        if not args.remove:
            created = await seed(session, args.days, args.per_day, random.Random(args.seed))
        await session.commit()
        total = await session.scalar(select(func.count()).select_from(Ticket))
    await engine.dispose()
    print(f"removed {removed} demo tickets, created {created}; {total} tickets in total")


if __name__ == "__main__":
    asyncio.run(main())
