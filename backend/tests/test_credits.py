"""Credit payouts, anti-farming rules and peer verification."""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from app.models.civic_action import CivicAction
from app.models.credit_daily_usage import CreditDailyUsage
from app.models.credit_transaction import CreditTransaction
from app.models.incident import CivicIncident
from app.models.user import User
from app.services import credits as credit_service
from app.services.errors import ConflictError, ForbiddenError, ValidationError
from app.services.intelligence import (
    action_catalog,
    apply_community_action,
    verify_civic_action,
)

from .helpers import DatabaseTestCase, SessionLocal


class CreditPolicyTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.author = self.make_user("author@test.local")
        self.verifier = self.make_user("verifier@test.local")
        self.authority = self.make_authority()
        self.incident = self.report(self.author, "Deep pothole on the CP inner ring outside the metro gate.")["incident"]

    def test_support_pays_immediately_and_only_once(self):
        action = apply_community_action(self.db, self.verifier, self.incident, "support", "I walk here daily.")
        self.assertEqual(action.credits_awarded, credit_service.CREDIT_MAP["support"])
        self.assertTrue(action.credits_released)
        self.assertEqual(self.verifier.credits, credit_service.CREDIT_MAP["support"])

        with self.assertRaises(ConflictError):
            apply_community_action(self.db, self.verifier, self.incident, "support", "Again!")
        self.db.refresh(self.verifier)
        self.assertEqual(self.verifier.credits, credit_service.CREDIT_MAP["support"])

    def test_repeated_actions_cannot_farm_credits_or_priority(self):
        for _ in range(6):
            try:
                apply_community_action(self.db, self.verifier, self.incident, "support", "support")
            except ConflictError:
                continue
        self.db.refresh(self.incident)
        self.db.refresh(self.verifier)
        self.assertEqual(self.incident.support_count, 1)
        self.assertEqual(self.verifier.credits, credit_service.CREDIT_MAP["support"])

    def test_evidence_claim_waits_for_confirmation(self):
        action = apply_community_action(
            self.db,
            self.author,
            self.incident,
            "add_evidence",
            "Uploaded a second photo.",
            "/uploads/evidence.jpg",
        )
        self.assertEqual(action.verification_status, "pending")
        self.assertEqual(action.credits_awarded, 0)
        self.assertFalse(action.credits_released)
        self.db.refresh(self.author)
        self.assertEqual(self.author.credits, credit_service.CREDIT_MAP["report"])

        verified = verify_civic_action(self.db, action, self.verifier, "Confirmed, I can see it too.")
        self.assertEqual(verified.verification_status, "verified")
        self.assertEqual(verified.credits_awarded, credit_service.CREDIT_MAP["add_evidence"])
        self.db.refresh(self.author)
        self.assertEqual(
            self.author.credits, credit_service.CREDIT_MAP["report"] + credit_service.CREDIT_MAP["add_evidence"]
        )

    def test_pending_action_cannot_be_used_to_award_credits_directly(self):
        action = apply_community_action(
            self.db,
            self.author,
            self.incident,
            "add_evidence",
            "Uploaded evidence.",
            "/uploads/evidence.jpg",
        )
        with self.assertRaises(ValidationError):
            credit_service.award_credits(
                self.db,
                self.author,
                credit_service.CREDIT_MAP["add_evidence"],
                "Unverified award",
                action.id,
            )
        self.assertEqual(
            self.db.query(CreditTransaction)
            .filter(CreditTransaction.action_id == action.id)
            .count(),
            0,
        )

    def test_evidence_requires_a_url(self):
        with self.assertRaises(ValidationError):
            apply_community_action(self.db, self.author, self.incident, "add_evidence", "no photo attached")

    def test_unknown_action_is_rejected(self):
        balance = self.author.credits
        with self.assertRaises(ValidationError):
            apply_community_action(self.db, self.author, self.incident, "make_me_rich", "please")
        self.db.refresh(self.author)
        self.assertEqual(self.author.credits, balance)
        self.assertEqual(
            self.db.query(CivicAction).filter(CivicAction.user_id == self.author.id).count(),
            0,
        )

    def test_a_citizen_cannot_confirm_their_own_action(self):
        action = apply_community_action(self.db, self.author, self.incident, "add_evidence", "photo", "/uploads/e.jpg")
        with self.assertRaises(ForbiddenError):
            verify_civic_action(self.db, action, self.author, "self approved")

    def test_high_value_claims_need_an_authority(self):
        action = apply_community_action(
            self.db,
            self.author,
            self.incident,
            "verify_fixed_problem",
            "Looks fixed to me.",
            "/uploads/after.jpg",
        )
        with self.assertRaises(ForbiddenError):
            verify_civic_action(self.db, action, self.verifier, "looks fine")

        verified = verify_civic_action(self.db, action, self.authority, "Before/after verified.")
        self.assertEqual(verified.verification_status, "verified")
        self.db.refresh(self.incident)
        self.assertEqual(self.incident.status, "resolved")

    def test_rejection_costs_the_claimant(self):
        action = apply_community_action(self.db, self.author, self.incident, "add_evidence", "photo", "/uploads/e.jpg")
        before = self.author.credits
        rejected = verify_civic_action(self.db, action, self.verifier, "This photo is of another street.", approve=False)
        self.assertEqual(rejected.verification_status, "rejected")
        self.db.refresh(self.author)
        self.assertLess(self.author.credits, before)
        penalties = (
            self.db.query(CreditTransaction)
            .filter(CreditTransaction.user_id == self.author.id, CreditTransaction.amount < 0)
            .count()
        )
        self.assertEqual(penalties, 1)

    def test_verifying_twice_is_a_conflict(self):
        action = apply_community_action(self.db, self.author, self.incident, "add_evidence", "photo", "/uploads/e.jpg")
        verify_civic_action(self.db, action, self.verifier, "ok")
        with self.assertRaises(ConflictError):
            verify_civic_action(self.db, action, self.authority, "also ok")

    def test_only_authorities_can_close_an_incident(self):
        from app.services.errors import ForbiddenError as FE
        from app.services.intelligence import resolve_incident

        with self.assertRaises(FE):
            resolve_incident(self.db, self.incident, self.verifier, "closing this myself")
        updated = resolve_incident(self.db, self.incident, self.authority, "Team fixed it.")
        self.assertEqual(updated.status, "resolved")
        with self.assertRaises(ConflictError):
            resolve_incident(self.db, updated, self.authority, "Resolve it again.")

    def test_community_confirmation_does_not_officially_resolve_incident(self):
        action = apply_community_action(
            self.db,
            self.author,
            self.incident,
            "physical_resolution",
            "I helped clear the blockage.",
            "/uploads/after.jpg",
        )
        verify_civic_action(self.db, action, self.verifier, "The contribution is genuine.")
        self.db.refresh(self.incident)
        self.assertEqual(self.incident.status, "in_progress")

    def test_terminal_incident_rejects_new_community_actions(self):
        from app.services.intelligence import resolve_incident

        resolve_incident(self.db, self.incident, self.authority, "Resolved by the city.")
        with self.assertRaises(ConflictError):
            apply_community_action(self.db, self.verifier, self.incident, "support", "It is still open.")

    def test_concurrent_duplicate_actions_create_one_action_and_one_award(self):
        user_id = self.verifier.id
        incident_id = self.incident.id
        barrier = Barrier(2)

        def submit_action():
            db = SessionLocal()
            try:
                user = db.query(User).filter(User.id == user_id).one()
                incident = db.query(CivicIncident).filter(CivicIncident.id == incident_id).one()
                barrier.wait(timeout=10)
                try:
                    action = apply_community_action(db, user, incident, "support", "Confirmed on site.")
                    return ("created", action.id)
                except ConflictError:
                    db.rollback()
                    return ("duplicate", None)
            except BaseException:
                db.rollback()
                raise
            finally:
                db.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(submit_action) for _ in range(2)]
            results = [future.result() for future in futures]

        self.assertCountEqual([result[0] for result in results], ["created", "duplicate"])
        self.db.expire_all()
        actions = (
            self.db.query(CivicAction)
            .filter(
                CivicAction.incident_id == incident_id,
                CivicAction.user_id == user_id,
                CivicAction.action_type == "support",
            )
            .all()
        )
        self.assertEqual(len(actions), 1)
        self.assertEqual(
            self.db.query(CreditTransaction).filter(CreditTransaction.action_id == actions[0].id).count(),
            1,
        )

    def test_credit_awards_are_idempotent(self):
        first = credit_service.award_credits(
            self.db,
            self.verifier,
            15,
            "Idempotency test award",
            idempotency_key="test:single-award",
        )
        self.db.commit()
        repeated = credit_service.award_credits(
            self.db,
            self.verifier,
            15,
            "Idempotency test award",
            idempotency_key="test:single-award",
        )
        self.db.commit()
        self.assertEqual(first, 15)
        self.assertEqual(repeated, 0)
        self.assertEqual(
            self.db.query(CreditTransaction)
            .filter(CreditTransaction.idempotency_key == "test:single-award")
            .count(),
            1,
        )

    def test_invalid_credit_transaction_is_rejected(self):
        starting_balance = self.verifier.credits
        with self.assertRaises(ValidationError):
            credit_service.award_credits(
                self.db,
                self.verifier,
                1.5,
                "Fractional award",
                idempotency_key="test:fractional",
            )
        with self.assertRaises(ValidationError):
            credit_service.award_credits(
                self.db,
                self.verifier,
                5,
                "Invalid action reference",
                action_id=-1,
            )
        self.db.refresh(self.verifier)
        self.assertEqual(self.verifier.credits, starting_balance)
        self.assertEqual(
            self.db.query(CreditTransaction)
            .filter(CreditTransaction.idempotency_key == "test:fractional")
            .count(),
            0,
        )

    def test_daily_credit_limit_is_cumulative_and_configurable(self):
        user = self.make_user("daily-cap@test.local")
        original_cap = credit_service.MAX_CREDITS_PER_DAY
        credit_service.MAX_CREDITS_PER_DAY = 20
        try:
            applied = [
                credit_service.award_credits(
                    self.db,
                    user,
                    amount,
                    f"Daily cap award {index}",
                    idempotency_key=f"test:daily-cap:{index}",
                )
                for index, amount in enumerate((15, 10, 5))
            ]
            self.db.commit()
        finally:
            credit_service.MAX_CREDITS_PER_DAY = original_cap

        self.assertEqual(applied, [15, 5, 0])
        self.db.refresh(user)
        self.assertEqual(user.credits, 20)
        amounts = [
            row[0]
            for row in self.db.query(CreditTransaction.amount)
            .filter(CreditTransaction.user_id == user.id)
            .all()
        ]
        self.assertEqual(sorted(amounts), [0, 5, 15])
        usage = (
            self.db.query(CreditDailyUsage)
            .filter(CreditDailyUsage.user_id == user.id)
            .one()
        )
        self.assertEqual(usage.credits_awarded, 20)

    def test_concurrent_duplicate_credit_awards_are_idempotent(self):
        user_id = self.verifier.id
        barrier = Barrier(2)

        def award():
            db = SessionLocal()
            try:
                user = db.query(User).filter(User.id == user_id).one()
                barrier.wait(timeout=10)
                applied = credit_service.award_credits(
                    db,
                    user,
                    20,
                    "Concurrent event",
                    idempotency_key="test:concurrent-event",
                )
                db.commit()
                return applied
            except BaseException:
                db.rollback()
                raise
            finally:
                db.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(award) for _ in range(2)]
            results = [future.result() for future in futures]

        self.assertCountEqual(results, [20, 0])
        self.db.expire_all()
        self.db.refresh(self.verifier)
        self.assertEqual(self.verifier.credits, 20)
        self.assertEqual(
            self.db.query(CreditTransaction)
            .filter(CreditTransaction.idempotency_key == "test:concurrent-event")
            .count(),
            1,
        )

    def test_daily_cap_is_atomic_for_concurrent_distinct_awards(self):
        user = self.make_user("concurrent-cap@test.local")
        original_cap = credit_service.MAX_CREDITS_PER_DAY
        credit_service.MAX_CREDITS_PER_DAY = 20
        user_id = user.id
        barrier = Barrier(2)

        def award(event_number: int):
            db = SessionLocal()
            try:
                recipient = db.query(User).filter(User.id == user_id).one()
                barrier.wait(timeout=10)
                applied = credit_service.award_credits(
                    db,
                    recipient,
                    20,
                    f"Concurrent cap award {event_number}",
                    idempotency_key=f"test:concurrent-cap:{event_number}",
                )
                db.commit()
                return applied
            except BaseException:
                db.rollback()
                raise
            finally:
                db.close()

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(award, (1, 2)))
        finally:
            credit_service.MAX_CREDITS_PER_DAY = original_cap

        self.assertCountEqual(results, [20, 0])
        self.db.expire_all()
        self.db.refresh(user)
        self.assertEqual(user.credits, 20)
        usage = (
            self.db.query(CreditDailyUsage)
            .filter(CreditDailyUsage.user_id == user_id)
            .one()
        )
        self.assertEqual(usage.credits_awarded, 20)

    def test_credit_ledger_and_balance_roll_back_together(self):
        starting_balance = self.verifier.credits
        credit_service.award_credits(
            self.db,
            self.verifier,
            12,
            "Rolled back award",
            idempotency_key="test:rollback",
        )
        self.db.flush()
        self.db.rollback()
        self.db.refresh(self.verifier)
        self.assertEqual(self.verifier.credits, starting_balance)
        self.assertEqual(
            self.db.query(CreditTransaction)
            .filter(CreditTransaction.idempotency_key == "test:rollback")
            .count(),
            0,
        )
        self.assertEqual(
            self.db.query(CreditDailyUsage)
            .filter(CreditDailyUsage.user_id == self.verifier.id)
            .count(),
            0,
        )

    def test_trust_drops_when_an_incident_is_flagged_repeatedly(self):
        for index in range(3):
            user = self.make_user(f"flag{index}@test.local")
            apply_community_action(self.db, user, self.incident, "flag", "looks wrong")
        self.db.refresh(self.incident)
        self.assertEqual(self.incident.flag_count, 3)
        self.assertEqual(self.incident.trust_status, "Suspicious")


class CreditCatalogTests(unittest.TestCase):
    def test_catalog_is_generated_from_the_enforced_policy(self):
        catalog = action_catalog()
        by_key = {row["key"]: row for row in catalog["actions"]}
        self.assertEqual(by_key["support"]["credits"], credit_service.CREDIT_MAP["support"])
        self.assertEqual(by_key["physical_resolution"]["credits"], credit_service.CREDIT_MAP["physical_resolution"])
        self.assertEqual(by_key["support"]["verification"], "immediate")
        self.assertEqual(by_key["physical_resolution"]["verification"], "peer")
        self.assertIn("daily_cap", catalog)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
