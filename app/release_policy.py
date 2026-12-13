"""Release authorization is separate from dependency readiness."""

# This reviewed portfolio release has a failed strict semantic quality gate.
# Changing this decision requires a separately reviewed release, not an env toggle.
AUTONOMOUS_DELIVERY_ALLOWED = False


def require_autonomous_delivery() -> None:
    """Prevent the normal unattended worker from starting in this release."""
    if not AUTONOMOUS_DELIVERY_ALLOWED:
        raise RuntimeError(
            "Unattended email delivery is disabled for this portfolio release. "
            "Use the read-only dashboard or the explicit sandbox smoke runner."
        )
