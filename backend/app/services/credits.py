"""Citizen Credits policy.

One place decides what an action is worth and whether it can pay out
immediately or has to be confirmed by somebody else first. Previously the
points table lived in the API layer, the policy table lived in the risk engine
and the UI had a third hardcoded copy — so most advertised rewards were never
actually paid. Everything now reads from :data:`CREDIT_MAP`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import case, or_, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import config
from ..models.civic_action import CivicAction
from ..models.credit_daily_usage import CreditDailyUsage
from ..models.credit_transaction import CreditTransaction
from ..models.user import User
from .clock import utcnow
from .errors import ConflictError, ForbiddenError, NotFoundError, ValidationError

# Point values from the specification's credit table.
CREDIT_MAP: dict[str, int] = {
    "report": 10,
    "verified_problem": 10,
    "useful_evidence": 5,
    "add_evidence": 5,
    "genuine_confirmation": 3,
    "support": 3,
    "valid_priority_flag": 2,
    "flag": 2,
    "help_resolve": 20,
    "volunteer": 20,
    "civic_initiative": 25,
    "report_leading_to_action": 15,
    "verify_fixed_problem": 5,
    "verify": 5,
    "physical_resolution": 20,
    "cleanup": 20,
    "community_action": 15,
    "awareness": 10,
    "authority_assistance": 15,
    "fake_report": -20,
    "spam_abuse": -10,
}

AI_IMAGE_PENALTY = -50


@dataclass(frozen=True)
class ActionPolicy:
    key: str
    label: str
    credits: int
    verification: str  # "immediate" | "peer" | "authority"
    repeatable: bool
    needs_evidence: bool = False
    description: str = ""


ACTION_POLICIES: dict[str, ActionPolicy] = {
    "support": ActionPolicy(
        "support", "Confirm this problem is real", CREDIT_MAP["support"], "immediate", False,
        description="You have seen the issue yourself. Small credit, logged once per citizen per incident.",
    ),
    "verify": ActionPolicy(
        "verify", "Verify on ground", CREDIT_MAP["verify"], "immediate", False,
        description="Independent on-ground verification of an existing report.",
    ),
    "flag": ActionPolicy(
        "flag", "Flag as inaccurate", CREDIT_MAP["flag"], "immediate", False,
        description="Report suspicious, duplicated or false evidence. Flags reduce the incident trust score.",
    ),
    "add_evidence": ActionPolicy(
        "add_evidence", "Add photo evidence", CREDIT_MAP["add_evidence"], "peer", False, needs_evidence=True,
        description="Attach a fresh photo. Credits are released once another citizen or an authority confirms it.",
    ),
    "community_action": ActionPolicy(
        "community_action", "CivicHelp contribution", CREDIT_MAP["community_action"], "peer", False,
        description="Coordinate, clean up or assist on the ground. Confirmed before credits release.",
    ),
    "volunteer": ActionPolicy(
        "volunteer", "Volunteer for repair drive", CREDIT_MAP["volunteer"], "peer", False,
        description="Join a physical repair or cleanup drive.",
    ),
    "cleanup": ActionPolicy(
        "cleanup", "Community cleanup", CREDIT_MAP["cleanup"], "peer", False,
        description="Participate in a sanitation or debris cleanup.",
    ),
    "physical_resolution": ActionPolicy(
        "physical_resolution", "Physically resolve the issue", CREDIT_MAP["physical_resolution"], "peer", False,
        needs_evidence=True,
        description="Fix the problem and upload after-photo proof.",
    ),
    "authority_assistance": ActionPolicy(
        "authority_assistance", "Assist the municipal authority", CREDIT_MAP["authority_assistance"], "peer", False,
        description="Help a department team with access, logistics or information.",
    ),
    "awareness": ActionPolicy(
        "awareness", "Neighbourhood awareness drive", CREDIT_MAP["awareness"], "peer", False,
        description="Run a local awareness activity around the hazard.",
    ),
    "verify_fixed_problem": ActionPolicy(
        "verify_fixed_problem", "Verify the fix (before/after)", CREDIT_MAP["verify_fixed_problem"], "authority", False,
        needs_evidence=True,
        description="Confirm with an after-photo that the issue is genuinely resolved.",
    ),
    "civic_initiative": ActionPolicy(
        "civic_initiative", "Organise a civic initiative", CREDIT_MAP["civic_initiative"], "authority", False,
        description="Run a wider neighbourhood initiative linked to this incident.",
    ),
}

# Actions a citizen may attach to an incident through the API.
PUBLIC_ACTIONS = set(ACTION_POLICIES)

# Evidence-only actions where the payload must carry a URL.
EVIDENCE_REQUIRED = {key for key, policy in ACTION_POLICIES.items() if policy.needs_evidence}

# Penalties applied by trust/review flows, never self-served.
PENALTIES = {"fake_report": CREDIT_MAP["fake_report"], "spam_abuse": CREDIT_MAP["spam_abuse"]}

MAX_CREDITS_PER_DAY = config.MAX_CREDITS_PER_DAY


def action_catalog() -> list[dict]:
    """Serialisable action table so the UI stops hardcoding the reward matrix."""
    return [
        {
            "key": policy.key,
            "label": policy.label,
            "credits": policy.credits,
            "verification": policy.verification,
            "repeatable": policy.repeatable,
            "needs_evidence": policy.needs_evidence,
            "description": policy.description,
        }
        for policy in ACTION_POLICIES.values()
    ]


def _reserve_daily_credits(db: Session, user_id: int, requested: int, usage_date: date) -> int:
    """Atomically reserve the positive portion of a user's daily credit allowance."""
    cap = MAX_CREDITS_PER_DAY
    increment = case(
        (CreditDailyUsage.credits_awarded >= cap, 0),
        (CreditDailyUsage.credits_awarded + requested <= cap, requested),
        else_=cap - CreditDailyUsage.credits_awarded,
    )
    values = {
        "user_id": user_id,
        "usage_date": usage_date,
        "credits_awarded": min(requested, cap),
        "last_award_amount": min(requested, cap),
    }

    dialect = db.get_bind().dialect.name
    if dialect == "sqlite":
        insert_statement = sqlite_insert(CreditDailyUsage).values(**values)
    elif dialect == "postgresql":
        insert_statement = postgresql_insert(CreditDailyUsage).values(**values)
    else:
        raise RuntimeError(f"Daily credit accounting is not supported for database dialect '{dialect}'.")

    statement = insert_statement.on_conflict_do_update(
        index_elements=[CreditDailyUsage.user_id, CreditDailyUsage.usage_date],
        set_={
            "credits_awarded": CreditDailyUsage.credits_awarded + increment,
            "last_award_amount": increment,
        },
    )
    db.execute(statement)
    return int(
        db.execute(
            select(CreditDailyUsage.last_award_amount).where(
                CreditDailyUsage.user_id == user_id,
                CreditDailyUsage.usage_date == usage_date,
            )
        ).scalar_one()
    )


def ensure_sqlite_write_transaction(db: Session) -> None:
    """Acquire SQLite's writer reservation before reading idempotency state."""
    if db.get_bind().dialect.name != "sqlite":
        return
    connection = db.connection()
    driver_connection = connection.connection.driver_connection
    if not driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def _existing_award(
    db: Session,
    user: User,
    idempotency_key: str,
    action_id: int | None,
    reason: str,
) -> CreditTransaction | None:
    predicates = [CreditTransaction.idempotency_key == idempotency_key]
    if action_id is not None:
        predicates.append(CreditTransaction.action_id == action_id)
    rows = db.query(CreditTransaction).filter(or_(*predicates)).all()
    if len(rows) > 1:
        raise ConflictError("The credit award key is associated with multiple ledger entries.")
    if not rows:
        return None

    existing = rows[0]
    if (
        existing.user_id != user.id
        or existing.reason != reason
        or (action_id is not None and existing.action_id != action_id)
    ):
        raise ConflictError("The credit award key is already associated with a different event.")
    return existing


def award_credits(
    db: Session,
    user: User,
    amount: int,
    reason: str,
    action_id: int | None = None,
    *,
    idempotency_key: str | None = None,
) -> int:
    """Atomically apply one idempotent credit event and return its applied delta."""
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise ValidationError("Credit amounts must be whole numbers.")
    if amount == 0:
        raise ValidationError("Credit transactions must change the account balance.")
    if action_id is not None and (
        isinstance(action_id, bool) or not isinstance(action_id, int) or action_id <= 0
    ):
        raise ValidationError("Action IDs must be positive integers.")
    if user.id is None or user.id <= 0:
        raise ValidationError("Credit awards require a saved user account.")

    if not isinstance(reason, str):
        raise ValidationError("Credit award reasons must be text.")
    reason = reason.strip()
    if not reason or len(reason) > 255:
        raise ValidationError("Credit award reasons must contain 1 to 255 characters.")

    if idempotency_key is None and action_id is not None:
        idempotency_key = f"civic-action:{action_id}"
    if (
        not isinstance(idempotency_key, str)
        or not idempotency_key
        or len(idempotency_key) > 200
        or idempotency_key != idempotency_key.strip()
    ):
        raise ValidationError("A valid credit award idempotency key is required.")

    if action_id is not None:
        action = db.get(CivicAction, action_id)
        if action is None:
            raise NotFoundError("Civic action not found.")
        if action.user_id != user.id:
            raise ForbiddenError("Credits can only be applied to the civic action owner's account.")
        policy = ACTION_POLICIES.get(action.action_type)
        if policy is None:
            raise ValidationError("Credits cannot be awarded for an unsupported civic action.")
        if amount > 0 and (
            action.verification_status != "verified" or amount != policy.credits
        ):
            raise ValidationError("Positive civic-action credits require a verified eligible action.")
        if amount < 0:
            expected_penalty = -min(
                abs(PENALTIES["spam_abuse"]),
                max(0, policy.credits // 2),
            )
            if action.verification_status != "rejected" or amount != expected_penalty:
                raise ValidationError("Civic-action penalties must match the rejection policy.")

    ensure_sqlite_write_transaction(db)
    existing = _existing_award(db, user, idempotency_key, action_id, reason)
    if existing is not None:
        db.refresh(user)
        return 0

    try:
        with db.begin_nested():
            saved_user = (
                db.query(User)
                .filter(User.id == user.id)
                .with_for_update()
                .populate_existing()
                .first()
            )
            if saved_user is None:
                raise NotFoundError("The credit recipient no longer exists.")

            usage_date = utcnow().date()
            reserved = _reserve_daily_credits(
                db,
                saved_user.id,
                max(0, amount),
                usage_date,
            )
            db.refresh(saved_user)

            if amount > 0:
                applied_amount = reserved
            elif amount < 0:
                applied_amount = max(amount, -max(0, saved_user.credits or 0))
            else:
                applied_amount = 0

            saved_user.credits = max(0, (saved_user.credits or 0) + applied_amount)
            db.add(
                CreditTransaction(
                    user_id=saved_user.id,
                    action_id=action_id,
                    idempotency_key=idempotency_key,
                    amount=applied_amount,
                    reason=reason,
                    created_at=utcnow(),
                )
            )
            db.flush()
    except IntegrityError:
        existing = _existing_award(db, user, idempotency_key, action_id, reason)
        if existing is None:
            raise
        db.refresh(user)
        return 0

    db.refresh(user)
    return applied_amount


def ledger_for_user(db: Session, user: User, limit: int = 25) -> list[dict]:
    rows = (
        db.query(CreditTransaction)
        .filter(CreditTransaction.user_id == user.id)
        .order_by(CreditTransaction.created_at.desc(), CreditTransaction.id.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "id": row.id,
            "amount": row.amount,
            "reason": row.reason,
            "action_id": row.action_id,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


def reputation_for_user(db: Session, user: User) -> dict:
    """Derive a reputation snapshot from the real ledger."""
    rows = db.query(CreditTransaction).filter(CreditTransaction.user_id == user.id).all()
    earned = sum(row.amount for row in rows if row.amount > 0)
    penalties = sum(row.amount for row in rows if row.amount < 0)
    score = max(0, min(100, 70 + (earned // 10) * 3 + penalties))
    tier = "Trusted Contributor" if score >= 90 else "Active Citizen" if score >= 78 else "New Contributor"
    return {
        "credits": user.credits or 0,
        "lifetime_earned": earned,
        "penalties": penalties,
        "reputation_score": score,
        "tier": tier,
        "ledger_entries": len(rows),
    }
