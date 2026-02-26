from __future__ import annotations

import smtplib
from email.mime.text import MIMEText


class EmailSender:
    def __init__(self, host: str, port: int, username: str, password: str) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password

    def send_html(self, to_addr: str, subject: str, html_body: str) -> None:
        msg = MIMEText(html_body, "html", "utf-8")
        msg["Subject"] = subject
        msg["From"] = self.username
        msg["To"] = to_addr

        with smtplib.SMTP_SSL(self.host, self.port) as server:
            server.login(self.username, self.password)
            server.sendmail(self.username, [to_addr], msg.as_string())
