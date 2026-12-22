"""English / Spanish message templates for alert channels."""
from __future__ import annotations

from app.alert_delivery.channels import (
    EMAIL, PUSH, SMS, TELEGRAM, WHATSAPP, clean_text,
)

_LIMITS = {SMS: 480, WHATSAPP: 1000, TELEGRAM: 3500, EMAIL: 8000, PUSH: 400}

_TEXT = {
    "en": {
        "urgent": "URGENT",
        "routine": "Update",
        "alert": "Lion BI {label}: {title}\n{body}",
        "footer_sms": "Open Lion BI for details. Reply STOP to unsubscribe.",
        "footer_whatsapp": "Open Lion BI for details. Reply STOP to stop these messages.",
        "footer_telegram": "Open Lion BI for details. Send /stop to stop these messages.",
        "footer_email": "You receive this because you chose email alerts in Lion BI Settings.",
        "code": "Your Lion BI alert verification code is {code}. It expires in 10 minutes. "
                "If you did not ask for it, ignore this message.",
        "stopped": "You will no longer receive Lion BI alerts here. Turn them back on in Lion BI Settings.",
        "linked": "This chat is now linked to your Lion BI alerts. Send /stop at any time to stop them.",
        "link_failed": "That link code is invalid or expired. Create a new one in Lion BI Settings.",
    },
    "es": {
        "urgent": "URGENTE",
        "routine": "Aviso",
        "alert": "Lion BI {label}: {title}\n{body}",
        "footer_sms": "Abra Lion BI para ver detalles. Responda STOP para darse de baja.",
        "footer_whatsapp": "Abra Lion BI para ver detalles. Responda STOP para dejar de recibir estos mensajes.",
        "footer_telegram": "Abra Lion BI para ver detalles. Envíe /stop para dejar de recibir estos mensajes.",
        "footer_email": "Recibe esto porque eligió alertas por correo en la Configuración de Lion BI.",
        "code": "Su código de verificación de alertas de Lion BI es {code}. Vence en 10 minutos. "
                "Si no lo solicitó, ignore este mensaje.",
        "stopped": "Ya no recibirá alertas de Lion BI aquí. Puede reactivarlas en la Configuración de Lion BI.",
        "linked": "Este chat ahora está vinculado a sus alertas de Lion BI. Envíe /stop para detenerlas.",
        "link_failed": "Ese código de vinculación no es válido o venció. Cree uno nuevo en la Configuración de Lion BI.",
    },
}


def _lang(language: str | None) -> dict[str, str]:
    return _TEXT.get((language or "en").lower(), _TEXT["en"])


def text(key: str, language: str | None, **fields: str) -> str:
    return _lang(language)[key].format(**fields)


def render_alert(channel: str, language: str | None, severity: str, title: str, body: str) -> dict[str, str]:
    """Return {'subject', 'text'} ready for the given channel."""
    t = _lang(language)
    label = t["urgent"] if severity == "urgent" else t["routine"]
    limit = _LIMITS.get(channel, 1000)
    safe_title = clean_text(title, 160)
    footer = t.get(f"footer_{channel}", "")
    room = max(40, limit - len(safe_title) - len(footer) - 40)
    safe_body = clean_text(body, room)
    message = t["alert"].format(label=label, title=safe_title, body=safe_body)
    if footer:
        message = f"{message}\n{footer}"
    return {"subject": f"Lion BI {label}: {safe_title}", "text": clean_text(message, limit)}
