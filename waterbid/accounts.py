"""Who is using WaterBid, and what their plan allows."""

from __future__ import annotations

from dataclasses import dataclass

from waterbid import config, db

FREE, PRO = "free", "pro"
PRO_PRICE = "$3/month"
PRO_FEATURES = (
    "Email alerts when an agency changes a deadline on your watchlist",
    "Saved searches with a daily email of new matching opportunities",
)


@dataclass(frozen=True)
class User:
    user_id: str
    email: str | None
    name: str | None
    email_verified: bool
    plan: str
    stripe_customer_id: str | None = None
    is_admin: bool = False

    @property
    def is_pro(self) -> bool:
        return self.plan == PRO or self.is_admin

    @property
    def display_name(self) -> str:
        return self.name or self.email or "Your account"


# A single-user install on one computer: the owner, with every feature.
LOCAL = User(db.LOCAL_USER, None, "Local user", True, PRO, is_admin=True)


def admin_emails() -> set[str]:
    raw = config.get_secret("ADMIN_EMAILS") or ""
    return {email.strip().casefold() for email in raw.split(",") if email.strip()}


def from_claims(claims: dict) -> User:
    """Create or update the account for a signed-in identity (OIDC claims)."""
    subject = str(claims.get("sub") or "").strip()
    if not subject:
        raise ValueError("The sign-in provider did not return an account ID.")
    email = str(claims.get("email") or "").strip() or None
    verified = bool(claims.get("email_verified"))
    row = db.upsert_user(subject, email, str(claims.get("name") or "").strip() or None, verified)
    return from_row(row)


def from_row(row: dict) -> User:
    email = row.get("email")
    verified = bool(row.get("email_verified"))
    # Admin rights require a verified address so nobody can claim one by signing up with it.
    admin = verified and bool(email) and email.casefold() in admin_emails()
    return User(row["user_id"], email, row.get("name"), verified, row.get("plan") or FREE,
                row.get("stripe_customer_id"), admin)
