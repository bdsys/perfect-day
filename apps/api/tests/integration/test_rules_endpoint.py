"""Integration tests for auto-creation rules CRUD, preview, and apply endpoints."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AutoCreationRule
from tests.fixtures.factories import make_event


async def _setup(client: AsyncClient, email: str):
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": "Password1!"}
    )
    token = r.json()["access_token"]
    auth = {"Authorization": f"Bearer {token}"}
    diary = (
        await client.post("/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=auth)
    ).json()
    return token, auth, diary


_SIMPLE_CONDITION = {
    "op": "AND",
    "children": [
        {"field": "title", "op": "contains", "value": "soccer"}
    ],
}


class TestListRules:
    async def test_list_rules_empty(self, client: AsyncClient, db_session: AsyncSession):
        """Empty list for a fresh diary."""
        _, auth, diary = await _setup(client, "rules-list-empty@example.com")

        r = await client.get(f"/v1/diaries/{diary['id']}/rules", headers=auth)
        assert r.status_code == 200
        assert r.json() == []

    async def test_create_and_list_rule(self, client: AsyncClient, db_session: AsyncSession):
        """Create a rule, then list — it shows up."""
        _, auth, diary = await _setup(client, "rules-create-list@example.com")

        body = {"name": "Soccer rule", "condition": _SIMPLE_CONDITION}
        r = await client.post(f"/v1/diaries/{diary['id']}/rules", json=body, headers=auth)
        assert r.status_code == 201
        created = r.json()
        assert created["name"] == "Soccer rule"
        assert created["enabled"] is True
        assert created["diary_id"] == diary["id"]

        r2 = await client.get(f"/v1/diaries/{diary['id']}/rules", headers=auth)
        assert r2.status_code == 200
        items = r2.json()
        assert len(items) == 1
        assert items[0]["id"] == created["id"]


class TestPatchRuleDeletedMeanwhile:
    @pytest.mark.parametrize("body", [{"condition": _SIMPLE_CONDITION}, {"name": "New"}])
    async def test_404_not_500(self, client: AsyncClient, db_session: AsyncSession, body):
        """The rule goes (another tab) after this request has loaded it."""
        _, auth, diary = await _setup(client, "rules-gone@example.com")
        url = f"/v1/diaries/{diary['id']}/rules"
        new = {"name": "Soccer", "condition": _SIMPLE_CONDITION}
        rule = (await client.post(url, json=new, headers=auth)).json()

        async def deleted_now(*args) -> None:
            await db_session.execute(
                delete(AutoCreationRule).where(AutoCreationRule.id == uuid.UUID(rule["id"]))
            )
            await db_session.commit()

        with patch("app.routers.v1.rules.ensure_diary_writable", side_effect=deleted_now):
            r = await client.patch(f"/v1/rules/{rule['id']}", json=body, headers=auth)

        assert r.status_code == 404


class TestCreateRule:
    async def test_create_rule_validates_condition(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Empty leaf value must be rejected with 422."""
        _, auth, diary = await _setup(client, "rules-validate@example.com")

        bad_body = {
            "name": "bad rule",
            "condition": {
                "op": "AND",
                "children": [{"field": "title", "op": "contains", "value": ""}],
            },
        }
        r = await client.post(f"/v1/diaries/{diary['id']}/rules", json=bad_body, headers=auth)
        assert r.status_code == 422

    async def test_create_rule_unknown_field_422(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Unknown field in leaf should 422."""
        _, auth, diary = await _setup(client, "rules-bad-field@example.com")

        bad_body = {
            "name": "bad field",
            "condition": {"field": "nonexistent_field", "op": "contains", "value": "x"},
        }
        r = await client.post(f"/v1/diaries/{diary['id']}/rules", json=bad_body, headers=auth)
        assert r.status_code == 422


class TestConditionValues:
    async def _create(self, client: AsyncClient, email: str, leaf: dict, **extra):
        _, auth, diary = await _setup(client, email)
        r = await client.post(
            f"/v1/diaries/{diary['id']}/rules",
            json={"name": "R", "condition": leaf, **extra},
            headers=auth,
        )
        return r, auth

    async def test_create_saves_tidied_values(self, client: AsyncClient):
        leaf = {"field": "title", "op": "contains", "value": " emma ", "case_sensitive": True}
        r, _ = await self._create(client, "rules-tidy-create@example.com", leaf)
        assert r.status_code == 201
        assert r.json()["condition"] == {"field": "title", "op": "contains", "value": "emma"}

    async def test_create_refuses_a_value_of_only_spaces(self, client: AsyncClient):
        leaf = {"field": "title", "op": "contains", "value": "   "}
        r, _ = await self._create(client, "rules-blank-create@example.com", leaf)
        assert r.status_code == 422

    async def test_patch_tidies_and_refuses_the_same_way(self, client: AsyncClient):
        leaf = {"field": "title", "op": "contains", "value": "soccer"}
        created, auth = await self._create(client, "rules-tidy-patch@example.com", leaf)
        url = f"/v1/rules/{created.json()['id']}"
        r = await client.patch(
            url, json={"condition": {**leaf, "value": " emma "}}, headers=auth
        )
        assert r.status_code == 200
        assert r.json()["condition"] == {**leaf, "value": "emma"}
        assert r.json()["conditions_edited"] is True  # whatever the rule's source
        r = await client.patch(url, json={"condition": {**leaf, "value": "   "}}, headers=auth)
        assert r.status_code == 422

    async def test_contains_word_is_accepted(self, client: AsyncClient):
        leaf = {"field": "title", "op": "contains_word", "value": "emma"}
        r, auth = await self._create(client, "rules-word@example.com", leaf)
        assert r.status_code == 201
        assert r.json()["condition"] == leaf
        r = await client.patch(
            f"/v1/rules/{r.json()['id']}",
            json={"condition": {**leaf, "value": "zoe"}},
            headers=auth,
        )
        assert r.status_code == 200

    async def test_only_the_server_sets_an_auto_source(self, client: AsyncClient):
        leaf = {"field": "title", "op": "contains", "value": "emma"}
        r, _ = await self._create(
            client, "rules-auto-source@example.com", leaf, source="auto_name"
        )
        assert r.status_code == 422
        r, auth = await self._create(client, "rules-source@example.com", leaf)
        assert r.status_code == 201
        assert r.json()["source"] == "user"
        assert r.json()["conditions_edited"] is False
        r = await client.patch(
            f"/v1/rules/{r.json()['id']}", json={"source": "auto_name"}, headers=auth
        )
        assert r.json()["source"] == "user"

    async def test_name_options_and_enabled_are_not_condition_edits(self, client: AsyncClient):
        leaf = {"field": "title", "op": "contains", "value": "emma"}
        r, auth = await self._create(client, "rules-not-edits@example.com", leaf)
        url = f"/v1/rules/{r.json()['id']}"
        for change in (
            {"name": "New"},
            {"enabled": False},
            {"options": {"recurring": "per_series", "multi_day": "spanning"}},
            {"condition": leaf},
        ):
            r = await client.patch(url, json=change, headers=auth)
            assert r.status_code == 200
            assert r.json()["conditions_edited"] is False


class TestGetRule:
    async def test_get_rule(self, client: AsyncClient, db_session: AsyncSession):
        """GET /v1/rules/{id} returns the correct rule."""
        _, auth, diary = await _setup(client, "rules-get@example.com")

        body = {"name": "Get rule", "condition": _SIMPLE_CONDITION}
        created = (
            await client.post(f"/v1/diaries/{diary['id']}/rules", json=body, headers=auth)
        ).json()

        r = await client.get(f"/v1/rules/{created['id']}", headers=auth)
        assert r.status_code == 200
        assert r.json()["id"] == created["id"]
        assert r.json()["name"] == "Get rule"

    async def test_get_rule_404(self, client: AsyncClient, db_session: AsyncSession):
        """Non-existent rule returns 404."""
        _, auth, _ = await _setup(client, "rules-get-404@example.com")

        r = await client.get(f"/v1/rules/{uuid.uuid4()}", headers=auth)
        assert r.status_code == 404


class TestPatchRule:
    async def test_patch_rule(self, client: AsyncClient, db_session: AsyncSession):
        """PATCH name field is updated; other fields unchanged."""
        _, auth, diary = await _setup(client, "rules-patch@example.com")

        body = {"name": "Original name", "condition": _SIMPLE_CONDITION}
        created = (
            await client.post(f"/v1/diaries/{diary['id']}/rules", json=body, headers=auth)
        ).json()

        r = await client.patch(
            f"/v1/rules/{created['id']}", json={"name": "Updated name"}, headers=auth
        )
        assert r.status_code == 200
        assert r.json()["name"] == "Updated name"
        # condition should be unchanged
        assert r.json()["condition"] == _SIMPLE_CONDITION

    async def test_patch_rule_condition_validates(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """PATCH with a bad condition returns 422."""
        _, auth, diary = await _setup(client, "rules-patch-validate@example.com")

        body = {"name": "Original", "condition": _SIMPLE_CONDITION}
        created = (
            await client.post(f"/v1/diaries/{diary['id']}/rules", json=body, headers=auth)
        ).json()

        r = await client.patch(
            f"/v1/rules/{created['id']}",
            json={"condition": {"field": "title", "op": "contains", "value": ""}},
            headers=auth,
        )
        assert r.status_code == 422


class TestDeleteRule:
    async def test_delete_rule(self, client: AsyncClient, db_session: AsyncSession):
        """DELETE → 204, then GET → 404."""
        _, auth, diary = await _setup(client, "rules-delete@example.com")

        body = {"name": "Delete me", "condition": _SIMPLE_CONDITION}
        created = (
            await client.post(f"/v1/diaries/{diary['id']}/rules", json=body, headers=auth)
        ).json()
        rule_id = created["id"]

        r = await client.delete(f"/v1/rules/{rule_id}", headers=auth)
        assert r.status_code == 204

        r2 = await client.get(f"/v1/rules/{rule_id}", headers=auth)
        assert r2.status_code == 404


class TestPreviewRule:
    async def test_preview_returns_matches(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Seed 3 events (2 matching), preview returns matched_count=2."""
        _, auth, diary = await _setup(client, "rules-preview-matches@example.com")
        diary_id = uuid.UUID(diary["id"])

        recent = datetime.now(tz=UTC) - timedelta(days=5)

        await make_event(
            db_session,
            diary_id=diary_id,
            payload={"summary": "soccer practice", "location": "", "description": "",
                     "start": {}, "end": {}, "status": "", "attendees": []},
            occurred_at=recent,
        )
        await make_event(
            db_session,
            diary_id=diary_id,
            payload={"summary": "Soccer tournament", "location": "Stadium",
                     "description": "", "start": {}, "end": {}, "status": "", "attendees": []},
            occurred_at=recent,
        )
        await make_event(
            db_session,
            diary_id=diary_id,
            payload={"summary": "Piano lesson", "location": "", "description": "",
                     "start": {}, "end": {}, "status": "", "attendees": []},
            occurred_at=recent,
        )

        r = await client.post(
            f"/v1/diaries/{diary['id']}/rules/preview",
            json={"condition": _SIMPLE_CONDITION},
            headers=auth,
        )
        assert r.status_code == 200
        data = r.json()
        assert data["matched_count"] == 2
        assert data["total_evaluated"] == 3
        assert data["threshold_exceeded"] is False
        assert len(data["sample"]) == 2

    async def test_preview_threshold_exceeded(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Seed 31 matching events — threshold_exceeded should be True."""
        _, auth, diary = await _setup(client, "rules-preview-threshold@example.com")
        diary_id = uuid.UUID(diary["id"])

        recent = datetime.now(tz=UTC) - timedelta(days=5)
        for i in range(31):
            await make_event(
                db_session,
                diary_id=diary_id,
                payload={"summary": f"soccer game {i}", "location": "", "description": "",
                         "start": {}, "end": {}, "status": "", "attendees": []},
                occurred_at=recent,
            )

        r = await client.post(
            f"/v1/diaries/{diary['id']}/rules/preview",
            json={"condition": _SIMPLE_CONDITION},
            headers=auth,
        )
        assert r.status_code == 200
        data = r.json()
        assert data["matched_count"] == 31
        assert data["threshold_exceeded"] is True
        # sample is capped at 10
        assert len(data["sample"]) == 10

    async def test_preview_validates_condition(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Bad condition returns 422."""
        _, auth, diary = await _setup(client, "rules-preview-validate@example.com")

        r = await client.post(
            f"/v1/diaries/{diary['id']}/rules/preview",
            json={"condition": {"field": "title", "op": "contains", "value": ""}},
            headers=auth,
        )
        assert r.status_code == 422


class TestApplyRule:
    async def test_apply_queues_backfill(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """POST /v1/rules/{id}/apply queues the backfill Celery task."""
        _, auth, diary = await _setup(client, "rules-apply@example.com")

        body = {"name": "Apply rule", "condition": _SIMPLE_CONDITION}
        created = (
            await client.post(f"/v1/diaries/{diary['id']}/rules", json=body, headers=auth)
        ).json()

        with patch("app.workers.tasks.apply_rule_backfill") as mock_celery_task:
            mock_celery_task.delay = MagicMock()
            r = await client.post(
                f"/v1/rules/{created['id']}/apply",
                json={"days": 30},
                headers=auth,
            )

        assert r.status_code == 200
        assert r.json()["queued"] is True
        mock_celery_task.delay.assert_called_once()

    async def test_apply_on_an_off_rule_is_refused_and_queues_nothing(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Row 84: the worker skips a rule that is off, so Apply on it is refused."""
        _, auth, diary = await _setup(client, "rules-apply-off@example.com")
        body = {"name": "Off rule", "condition": _SIMPLE_CONDITION}
        created = (
            await client.post(f"/v1/diaries/{diary['id']}/rules", json=body, headers=auth)
        ).json()
        r = await client.patch(f"/v1/rules/{created['id']}", json={"enabled": False}, headers=auth)
        assert r.status_code == 200

        with patch("app.workers.tasks.apply_rule_backfill") as mock_task:
            mock_task.delay = MagicMock()
            r = await client.post(
                f"/v1/rules/{created['id']}/apply", json={"days": 30}, headers=auth
            )
        assert (r.status_code, r.json()["error"]["message"]) == (409, "rule_disabled")
        mock_task.delay.assert_not_called()

        r = await client.patch(f"/v1/rules/{created['id']}", json={"enabled": True}, headers=auth)
        assert r.status_code == 200
        with patch("app.workers.tasks.apply_rule_backfill") as mock_task:
            mock_task.delay = MagicMock()
            r = await client.post(
                f"/v1/rules/{created['id']}/apply", json={"days": 30}, headers=auth
            )
        assert (r.status_code, r.json()) == (200, {"queued": True})
        mock_task.delay.assert_called_once()

    async def test_apply_broker_down_still_200(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """If the broker is down, apply returns 200 anyway (best-effort)."""
        _, auth, diary = await _setup(client, "rules-apply-broker-down@example.com")

        body = {"name": "Broker down rule", "condition": _SIMPLE_CONDITION}
        created = (
            await client.post(f"/v1/diaries/{diary['id']}/rules", json=body, headers=auth)
        ).json()

        with patch("app.workers.tasks.apply_rule_backfill") as mock_task:
            mock_task.delay.side_effect = Exception("broker unavailable")
            r = await client.post(
                f"/v1/rules/{created['id']}/apply",
                json={"days": 7},
                headers=auth,
            )

        assert r.status_code == 200
        assert r.json()["queued"] is True


class TestRuleIsolation:
    async def test_cannot_access_other_users_rule(
        self, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        """User B cannot access a rule belonging to User A's diary."""
        # User A creates a rule
        _, auth_a, diary_a = await _setup(client, "rules-idor-user-a@example.com")
        rule = (
            await client.post(
                f"/v1/diaries/{diary_a['id']}/rules",
                json={
                    "name": "A rule",
                    "condition": {"op": "AND", "children": [
                        {
                            "field": "title",
                            "op": "contains",
                            "value": "test",
                            "case_sensitive": False,
                        }
                    ]},
                },
                headers=auth_a,
            )
        ).json()

        # User B tries to access it
        r_b = await client.post(
            "/v1/auth/register",
            json={
                "ai_agreement": True,
                "email": "rules-idor-user-b@example.com",
                "password": "Password1!",
            },
        )
        auth_b = {"Authorization": f"Bearer {r_b.json()['access_token']}"}

        r = await client.get(f"/v1/rules/{rule['id']}", headers=auth_b)
        assert r.status_code == 404
