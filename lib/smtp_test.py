"""hydra test email: sends one test email with Hydra's SMTP settings, from the keep-api container.

keep-api is the container that sends the real emails, so this tests the same settings, password
and network path. Runs there as `python3 - <address>`; prints one result line:
OK / AUTH <code> <message> / TLS <message> / NET <message> / ERR <message>.
"""
import os
import smtplib
import ssl
import sys
from email.message import EmailMessage


def main() -> int:
    """Signs in (when SMTP_USER is set), sends the test email, prints the result."""
    host = os.environ.get("SMTP_HOST", "")
    port = int(os.environ.get("SMTP_PORT", "587") or 587)
    enc = (os.environ.get("SMTP_ENCRYPTION", "TLS") or "TLS").upper()
    user = os.environ.get("SMTP_USER", "")
    sender = os.environ.get("HYDRA_MAIL_FROM", "") or user
    to = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        with open("/run/secrets/smtp_password", encoding="utf-8") as fh:
            password = fh.read().strip()
    except OSError:
        password = ""
    if not host:
        print("ERR SMTP_HOST is empty — set it in ./install.sh, option 1 (Email)")
        return 2
    if user and not password:
        print("ERR the SMTP password is empty — ./install.sh, option 1 (Email)")
        return 2
    msg = EmailMessage()
    msg["Subject"] = "[Hydra] Test email"
    msg["From"] = sender
    msg["To"] = to
    msg.set_content("This is a test email from Hydra AIOps (hydra test email).\n"
                    f"SMTP {host}:{port} ({enc}), user {user or '—'}.\n")
    ctx = ssl.create_default_context()
    try:
        if enc == "SSL":
            smtp = smtplib.SMTP_SSL(host, port, timeout=20, context=ctx)
        else:
            smtp = smtplib.SMTP(host, port, timeout=20)
            smtp.ehlo()
            if enc == "TLS":
                smtp.starttls(context=ctx)
                smtp.ehlo()
        with smtp:
            if user:
                smtp.login(user, password)
            smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        text = exc.smtp_error.decode("utf-8", "replace") if isinstance(exc.smtp_error, bytes) else str(exc.smtp_error)
        print(f"AUTH {exc.smtp_code} {' '.join(text.split())[:200]}")
        return 3
    except ssl.SSLError as exc:
        print(f"TLS {exc}")
        return 4
    except (OSError, TimeoutError) as exc:
        print(f"NET {exc}")
        return 5
    except smtplib.SMTPException as exc:
        print(f"ERR {exc}")
        return 6
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
