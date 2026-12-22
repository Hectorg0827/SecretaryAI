"""
Alert delivery channels.

Sends Lola's INTERNAL alerts to a company's own users over the channels each
user chose: app push (Expo), email, SMS text and WhatsApp (Twilio, or Meta
WhatsApp Cloud API) and Telegram.

Safety rules enforced here:
  * Recipients are resolved from the users table by company_id. The
    dispatcher never accepts a phone number, email address or chat id from
    its caller, so it cannot message customers or another tenant.
  * SMS / WhatsApp / Telegram / email are each behind their own config flag,
    default off. Provider keys come from the environment only.
  * Text channels need explicit opt-in consent plus a verification code.
    STOP (and Spanish equivalents) on the signed inbound webhook revokes it.
  * Every delivery has an idempotency key, a retry budget with exponential
    backoff, per-user and per-company rate limits, and a delivery log row.
"""
