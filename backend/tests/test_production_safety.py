"""Production configuration and demo-seeding safety tests."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import subprocess
import sys
import unittest
from unittest.mock import patch

from .helpers import BACKEND_DIR, DatabaseTestCase, TEMP_DIR
from app import config, main
from app.core.security import verify_password
from app.services.seed import ensure_user, seed_if_empty


class ProductionConfigurationTests(unittest.TestCase):
    def test_production_startup_rejects_an_unset_jwt_secret(self) -> None:
        env = os.environ.copy()
        for key in ("APP_ENV", "SEED_DEMO_DATA", "JWT_SECRET_KEY"):
            env.pop(key, None)
        env.update(
            {
                "APP_ENV": "production",
                "PYTHON_DOTENV_DISABLED": "1",
                "PYTHONPATH": str(BACKEND_DIR),
            }
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from app import config; config.validate_production_config()",
            ],
            cwd=BACKEND_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("JWT_SECRET_KEY", result.stderr)

    def test_seed_setting_defaults_to_local_only(self) -> None:
        for app_env, expected in (("development", True), ("production", False)):
            with self.subTest(app_env=app_env):
                env = os.environ.copy()
                for key in ("APP_ENV", "SEED_DEMO_DATA", "JWT_SECRET_KEY"):
                    env.pop(key, None)
                env.update(
                    {
                        "APP_ENV": app_env,
                        "PYTHON_DOTENV_DISABLED": "1",
                        "PYTHONPATH": str(BACKEND_DIR),
                    }
                )
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "import json; from app import config; "
                        "print(json.dumps(config.SEED_DEMO_DATA))",
                    ],
                    cwd=BACKEND_DIR,
                    env=env,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(json.loads(result.stdout.strip()), expected)

    def test_production_secret_validation_rejects_missing_default_and_placeholders(self) -> None:
        invalid_secrets = (
            "",
            config.DEV_JWT_SECRET,
            config.DEV_JWT_SECRET.upper(),
            f"{config.DEV_JWT_SECRET}-production",
            "replace-with-a-long-random-secret",
            "your-secret-key-that-is-long-enough-to-pass-length",
            "smoke-test-secret-not-for-production",
            "x" * 31,
        )
        with patch.object(config, "IS_PRODUCTION", True):
            for value in invalid_secrets:
                with self.subTest(secret=value):
                    with patch.object(config, "JWT_SECRET_KEY", value):
                        with self.assertRaisesRegex(RuntimeError, "JWT_SECRET_KEY"):
                            config.validate_production_config()

            with patch.object(config, "JWT_SECRET_KEY", secrets.token_urlsafe(48)):
                config.validate_production_config()

    def test_non_production_may_keep_the_local_development_secret(self) -> None:
        with (
            patch.object(config, "IS_PRODUCTION", False),
            patch.object(config, "JWT_SECRET_KEY", config.DEV_JWT_SECRET),
        ):
            config.validate_production_config()

    def test_production_lifespan_fails_before_database_startup_on_unsafe_secret(self) -> None:
        async def start_application() -> None:
            async with main.lifespan(main.app):
                pass

        with (
            patch.object(config, "IS_PRODUCTION", True),
            patch.object(config, "JWT_SECRET_KEY", config.DEV_JWT_SECRET),
            patch.object(main, "adopt_legacy_database") as adopt_legacy_database,
        ):
            with self.assertRaisesRegex(RuntimeError, "JWT_SECRET_KEY"):
                asyncio.run(start_application())
            adopt_legacy_database.assert_not_called()


class ProductionSeedingTests(DatabaseTestCase):
    def test_production_skips_demo_accounts_and_complaints_even_if_enabled(self) -> None:
        with (
            patch.object(config, "IS_PRODUCTION", True),
            patch.object(config, "SEED_DEMO_DATA", True),
        ):
            result = seed_if_empty(self.db)

        self.assertFalse(result["seeded"])
        self.assertIn("production", result["reason"])
        self.assertEqual(self.db.query(main.User).count(), 0)
        self.assertEqual(self.db.query(main.Post).count(), 0)
        self.assertEqual(self.db.query(main.CivicIncident).count(), 0)

    def test_demo_authority_cannot_be_created_directly_in_production(self) -> None:
        with patch.object(config, "IS_PRODUCTION", True):
            with self.assertRaisesRegex(RuntimeError, "cannot be created in production"):
                ensure_user(
                    self.db,
                    "Delhi Authority",
                    "authority@citypulse.local",
                    role="authority",
                )

        self.assertEqual(self.db.query(main.User).count(), 0)

    def test_existing_demo_seed_accounts_block_production_startup_seeding(self) -> None:
        with patch.object(config, "IS_PRODUCTION", False):
            ensure_user(self.db, "Delhi Authority", "authority@citypulse.local", role="authority")

        with patch.object(config, "IS_PRODUCTION", True):
            with self.assertRaisesRegex(RuntimeError, "contains CityPulse demo-seed accounts"):
                seed_if_empty(self.db)

    def test_local_demo_seed_remains_usable_without_logging_or_returning_password(self) -> None:
        seed_results: list[dict] = []
        original_seed = seed_if_empty

        def capture_seed_result(db):
            result = original_seed(db)
            seed_results.append(result)
            return result

        async def start_application() -> None:
            async with main.lifespan(main.app):
                pass

        with (
            patch.object(config, "IS_PRODUCTION", False),
            patch.object(config, "SEED_DEMO_DATA", True),
            patch.object(main, "adopt_legacy_database"),
            patch.object(main, "apply_additive_migrations", return_value=[]),
            patch.object(main, "prepare_alembic"),
            patch.object(main, "seed_if_empty", side_effect=capture_seed_result),
            patch.object(main, "escalation_sweep"),
            patch.object(main, "UPLOAD_DIR", TEMP_DIR / "production-safety-uploads"),
            self.assertLogs("citypulse", level="INFO") as captured,
        ):
            asyncio.run(start_application())

        self.assertTrue(seed_results[0]["seeded"])
        self.assertNotIn("password", seed_results[0])
        self.assertNotIn(config.DEMO_PASSWORD, "\n".join(captured.output))
        citizen = self.db.query(main.User).filter_by(email="citizen@citypulse.local").one()
        self.assertTrue(verify_password(config.DEMO_PASSWORD, citizen.password_hash))
