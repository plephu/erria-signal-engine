"""CRM export ingestion (accounts + contacts CSV)."""

from __future__ import annotations

import csv
from pathlib import Path

from ..models import CanonicalCompany


def load_crm(accounts_csv: Path, contacts_csv: Path) -> list[CanonicalCompany]:
    """Seed the canonical company registry from the CRM export.

    Contact email domains are folded into the matching account so entity
    resolution can use exact-domain matching for inbound email senders.
    """
    companies: dict[str, CanonicalCompany] = {}

    with accounts_csv.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            account_id = row["account_id"].strip()
            domains = [d.strip().lower() for d in row.get("domains", "").split(";") if d.strip()]
            companies[account_id] = CanonicalCompany(
                id=f"CMP-{account_id}",
                name=row["name"].strip(),
                aliases=[a.strip() for a in row.get("aliases", "").split(";") if a.strip()],
                domains=domains,
                country=row.get("country") or None,
                crm_account_id=account_id,
                relationship=row.get("relationship", "none").strip() or "none",
                notes=row.get("notes") or None,
            )

    with contacts_csv.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            account_id = row["account_id"].strip()
            email = row.get("email", "").strip().lower()
            if not email or "@" not in email or account_id not in companies:
                continue
            domain = email.split("@", 1)[1]
            company = companies[account_id]
            if domain not in company.domains:
                company.domains.append(domain)

    return list(companies.values())
