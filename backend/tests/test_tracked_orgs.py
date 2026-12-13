"""Tests for editing tracked orgs (Companies of interest)."""

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from app.api.tracked_orgs import update_tracked_org
from app.models import TrackedOrg, TrackedOrgUpdate


class TestUpdateTrackedOrg:
    def test_updates_name_domain_and_clears_aliases(self, session: Session) -> None:
        org = TrackedOrg(
            name="ECS",
            domain="exampletech.com",
            domain_aliases="old.exampletech.com",
        )
        session.add(org)
        session.commit()

        updated = update_tracked_org(
            org.id,
            TrackedOrgUpdate(
                name="ExampleOrg (ECS)",
                domain="https://ExampleOrg.com/",
                domain_aliases="",
            ),
            session=session,
        )
        assert updated.name == "ExampleOrg (ECS)"
        assert updated.domain == "exampleorg.com"
        assert updated.domain_aliases is None

    def test_rejects_duplicate_domain(self, session: Session) -> None:
        first = TrackedOrg(name="ExampleOrg", domain="exampleorg.com")
        second = TrackedOrg(name="ECS", domain="exampletech.com")
        session.add_all([first, second])
        session.commit()

        with pytest.raises(HTTPException) as exc:
            update_tracked_org(
                second.id,
                TrackedOrgUpdate(domain="exampleorg.com"),
                session=session,
            )
        assert exc.value.status_code == 409

    def test_marks_org_consulting(self, session: Session) -> None:
        org = TrackedOrg(name="ExampleCo", domain="examplecoassociates.com")
        session.add(org)
        session.commit()

        updated = update_tracked_org(
            org.id,
            TrackedOrgUpdate(is_staffing=False, is_consulting=True),
            session=session,
        )
        assert updated.is_consulting is True
        assert updated.is_staffing is False

    def test_rejects_staffing_and_consulting_together(self, session: Session) -> None:
        org = TrackedOrg(
            name="ExampleCo", domain="examplecoassociates.com", is_staffing=True
        )
        session.add(org)
        session.commit()

        with pytest.raises(HTTPException) as exc:
            update_tracked_org(
                org.id,
                TrackedOrgUpdate(is_consulting=True),
                session=session,
            )
        assert exc.value.status_code == 422
