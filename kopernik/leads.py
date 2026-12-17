"""Leady: zapis, powiadomienie zespołu i mail z linkiem do pełnego raportu."""
import re
import smtplib
import time
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape

from . import store
from .access import unlock_link
from .config import (BRAND_LOGO_URL, BRAND_SITE_URL, CLUTCH_PROFILE_URL, LEADS_EMAIL, SMTP_HOST, SMTP_PASS, SMTP_PORT,
                     SMTP_USER, log)

EMAIL = re.compile(r"[^@\s<>\",;]{1,64}@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,24}", re.I)
UPLOADS = "https://strategiczni.pl/wp-content/uploads"
BADGES = [(f"{UPLOADS}/2026/02/Top-Clutch-Seo-Company-Poland-2026-278x300.png", "Top SEO Company Poland 2026"),
          (f"{UPLOADS}/2026/02/Top-Clutch-Sem-Company-Poland-2026-278x300.png", "Top SEM Company Poland 2026"),
          (f"{UPLOADS}/2026/02/Top-Clutch-Social-Media-Marketing-Company-Poland-2026-278x300.png", "Top Social Media Poland 2026"),
          (f"{UPLOADS}/2024/05/global_award_spring_2024-300x257.png", "Clutch Global Award Spring 2024")]


class MailError(RuntimeError):
    pass


def send(to: str, subject: str, body: str, html: str = "") -> None:
    if not (SMTP_USER and SMTP_PASS):
        raise MailError("Brak SMTP_USER lub SMTP_PASS.")
    message = MIMEMultipart("alternative")
    message["Subject"], message["From"], message["To"] = subject, SMTP_USER, to
    message.attach(MIMEText(body, "plain", "utf-8"))
    if html:
        message.attach(MIMEText(html, "html", "utf-8"))
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as smtp:
            smtp.starttls()
            smtp.login(SMTP_USER, SMTP_PASS)
            smtp.sendmail(SMTP_USER, [to], message.as_bytes())
    except (OSError, smtplib.SMTPException) as exc:
        log.error("SMTP: %s", type(exc).__name__)
        raise MailError(f"{type(exc).__name__}: wysyłka nie powiodła się.") from exc


def capture(email: str, domain: str, score: int | None) -> dict:
    """Zapisuje leada i wysyła link. MailError oznacza, że użytkownik nie dostał maila."""
    key = re.sub(r"[^a-z0-9]+", "_", email.lower())
    seen = store.get("lead_emails", key)
    record = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "email": email, "url": domain,
              "score": score, "returning": bool(seen)}
    store.put("leads", f"{int(time.time() * 1000)}_{key}"[:200], record)
    try:
        send(LEADS_EMAIL or SMTP_USER, f"[Kopernik] {'Powrót' if seen else 'Lead'}: {domain}",
             f"Nowy lead z audytu AI SEO\n\nE-mail: {email}\nDomena: {domain}\nWynik: {score if score is not None else 'brak'}\n"
             f"{'Ten adres był już w bazie.' if seen else ''}\n")
    except MailError as exc:
        log.error("Powiadomienie o leadzie: %s", exc)

    # Stare wpisy nie mają pola domain, więc nie wiemy, którego raportu dotyczyły.
    if seen and seen.get("domain") != domain:
        return {"status": "already_seen", "message": "Z tego adresu pobrano już raport. Jeśli chcesz sprawdzić kolejną domenę "
                                                     "albo konkurencję, napisz do nas, a przygotujemy porównanie."}
    link = unlock_link(domain)
    send(email, f"Pełny raport AI SEO dla {domain}", _text(link, domain), _html(link, domain))
    store.put("lead_emails", key, {"email": email, "domain": domain, "ts": record["ts"]})
    return {"status": "sent", "message": "Link do pełnego raportu wysłaliśmy na podany adres e-mail."}


def _text(link: str, domain: str) -> str:
    return (f"Dzień dobry,\n\ndziękujemy za skorzystanie z audytu AI SEO. Pełny raport dla domeny {domain}:\n\n{link}\n\n"
            "W raporcie są wszystkie wykryte błędy, sposób ich naprawy i brakujące tematy.\n\n"
            "Chcesz omówić wyniki? Odpisz na tę wiadomość.\n\nPozdrawiamy,\nStrategiczni\n")


def _html(link: str, domain: str) -> str:
    font = "font-family:'Helvetica Neue',Helvetica,Arial,sans-serif;"
    link, domain = escape(link), escape(domain)
    badges = "".join(f'<td align="center" valign="middle" style="padding:0 6px;"><img src="{u}" alt="{a}" width="60" '
                     f'style="width:60px;height:auto;display:block;"></td>' for u, a in BADGES)
    return f"""<!doctype html>
<html lang="pl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light only"></head>
<body style="margin:0;padding:0;background:#ECEAE3;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#ECEAE3;">
<tr><td align="center" style="padding:24px 12px;">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="width:600px;max-width:600px;background:#FFFFFF;border:1px solid #E5E3DA;border-radius:10px;overflow:hidden;">
<tr><td align="center" bgcolor="#0A0A0A" style="background:#0A0A0A;padding:30px 24px;">
<img src="{escape(BRAND_LOGO_URL)}" alt="Strategiczni" width="240" style="display:block;width:240px;max-width:80%;height:auto;margin:0 auto;">
</td></tr>
<tr><td style="padding:34px 36px 6px;{font}color:#1F1F1F;font-size:16px;line-height:1.6;">
<p style="margin:0 0 16px;">Dzień dobry,</p>
<p style="margin:0 0 16px;">dziękujemy za skorzystanie z audytu AI SEO. Pełny raport dla domeny <strong style="color:#0A0A0A;">{domain}</strong> jest gotowy.</p>
</td></tr>
<tr><td align="center" style="padding:10px 36px 26px;">
<table role="presentation" cellpadding="0" cellspacing="0"><tr><td align="center" bgcolor="#b88f3a" style="border-radius:6px;">
<a href="{link}" target="_blank" style="display:inline-block;padding:15px 36px;{font}font-size:16px;font-weight:700;color:#0A0A0A;text-decoration:none;">Otwórz pełny raport</a>
</td></tr></table>
<p style="margin:14px 0 0;{font}font-size:12px;color:#6B6B68;">Link działa od razu, bez logowania.</p>
</td></tr>
<tr><td style="padding:0 36px 28px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="#F7F6F1" style="background:#F7F6F1;border:1px solid #E5E3DA;border-radius:8px;">
<tr><td style="padding:20px 22px;{font}color:#1F1F1F;font-size:15px;line-height:1.6;">
<p style="margin:0 0 10px;font-weight:700;color:#0A0A0A;">W raporcie:</p>
<p style="margin:0 0 6px;">wszystkie wykryte błędy ze wskazaniem podstrony i sposobem naprawy,</p>
<p style="margin:0 0 6px;">pytania kupujących, na które strona jeszcze nie odpowiada,</p>
<p style="margin:0;">tematy do dopisania, żeby AI miało co cytować.</p>
</td></tr></table></td></tr>
<tr><td style="padding:0 36px 30px;{font}color:#1F1F1F;font-size:15px;line-height:1.6;">
<p style="margin:0;">Chcesz omówić wyniki albo sprawdzić, jak wypadasz na tle konkurencji? Odpisz na tę wiadomość.</p>
</td></tr>
<tr><td style="padding:0 36px 30px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="#F7F6F1" style="background:#F7F6F1;border:1px solid #E5E3DA;border-radius:8px;">
<tr><td style="padding:20px 22px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
<td valign="middle" style="{font}"><span style="font-size:26px;font-weight:700;color:#0A0A0A;">5.0</span>
<span style="color:#b88f3a;font-size:18px;letter-spacing:1px;">★★★★★</span><br>
<span style="color:#6B6B68;font-size:12px;"><strong style="color:#1F1F1F;">28</strong> zweryfikowanych recenzji na Clutch.co</span></td>
<td valign="middle" align="right"><a href="{escape(CLUTCH_PROFILE_URL)}" target="_blank" style="display:inline-block;background:#0A0A0A;color:#FFFFFF;border-radius:4px;padding:9px 15px;{font}font-size:12px;font-weight:700;text-decoration:none;">Przeczytaj opinie</a></td>
</tr></table>
<table role="presentation" cellpadding="0" cellspacing="0" align="center" style="margin:16px auto 0;"><tr>{badges}</tr></table>
</td></tr></table></td></tr>
<tr><td style="padding:18px 36px 28px;border-top:1px solid #E5E3DA;{font}color:#9A9A97;font-size:11px;line-height:1.6;text-align:center;">
Strategiczni · <a href="{escape(BRAND_SITE_URL)}" target="_blank" style="color:#6B6B68;text-decoration:none;">strategiczni.pl</a><br>
Otrzymujesz tę wiadomość, ponieważ ten adres podano w formularzu audytu AI SEO.
</td></tr></table></td></tr></table></body></html>"""
