from email.message import EmailMessage
from html import escape
from urllib.parse import urlencode

import aiosmtplib

from studyhub_core.config import Settings


def build_verification_message(
    recipient: str, link: str, sender: str, *, link_text: str = ""
) -> EmailMessage:
    label = link_text.strip() or "Подтвердить email"
    intro = "Чтобы завершить регистрацию в StudyHub, подтвердите адрес электронной почты."
    disclaimer = "Если вы не создавали аккаунт в StudyHub, проигнорируйте это письмо."
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = "Подтвердите email в StudyHub"
    message.set_content(f"{intro}\n\n{label}\n{link}\n\n{disclaimer}")
    message.add_alternative(
        f'<p>{intro}</p><p><a href="{escape(link)}">{escape(label)}</a></p><p>{disclaimer}</p>',
        subtype="html",
    )
    return message


async def send_verification_email(
    recipient: str, token: str, settings: Settings, *, origin: str
) -> None:
    if not settings.emails_enabled:
        return
    fragment = urlencode({"verify-email": token})
    link = f"{origin}/#{fragment}"
    password = (
        settings.smtp_password.get_secret_value() if settings.smtp_password is not None else None
    )
    await aiosmtplib.send(
        build_verification_message(
            recipient,
            link,
            str(settings.smtp_from_email),
            link_text=settings.verification_email_link_text,
        ),
        hostname=settings.smtp_host,
        port=settings.smtp_port,
        username=settings.smtp_username,
        password=password,
        start_tls=settings.smtp_start_tls,
        use_tls=settings.smtp_use_tls,
        timeout=settings.smtp_timeout_seconds,
    )
