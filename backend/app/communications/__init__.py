"""Email & communications: triage, attachment reading, drafts and follow-ups.

Nothing in this package sends email or posts to another module. Triage and
extraction produce suggestions and review-only drafts; outbound email only
leaves through the existing approval queue and durable execution gateway.
"""
