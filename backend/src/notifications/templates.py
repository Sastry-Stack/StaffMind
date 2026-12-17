
from __future__ import annotations

from html import escape


BRAND_NAME = "StaffMind"
NAVY = "#0F2547"
BLUE = "#0564B7"
INK = "#1F2937"
MUTED = "#6B7280"
HAIRLINE = "#E5E7EB"
CANVAS = "#F3F4F6"
FONT = "Segoe UI,Roboto,Helvetica,Arial,sans-serif"


def _shell(*, title: str, body_html: str, badge: str = "") -> str:
    mark = "S"
    badge_cell = (
        f'<td align="right" style="font:600 12px {FONT};color:#9DB2D6;'
        f'letter-spacing:.04em">{escape(badge)}</td>'
        if badge else '<td></td>'
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}</title></head>
<body style="margin:0;padding:0;background:{CANVAS}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
       style="background:{CANVAS};padding:24px 12px">
 <tr><td align="center">
  <table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"
         style="width:600px;max-width:100%;background:#FFFFFF;border:1px solid {HAIRLINE}">
   <!-- header -->
   <tr><td style="background:{NAVY};padding:18px 24px">
     <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>
       <td width="32" height="32" align="center" valign="middle" bgcolor="{BLUE}"
           style="width:32px;height:32px;background:{BLUE};border-radius:8px;
                  font:700 19px {FONT};color:#FFFFFF;line-height:32px">{mark}</td>
       <td valign="middle" style="padding-left:12px;font:700 18px {FONT};
                                  color:#FFFFFF;white-space:nowrap">{BRAND_NAME}</td>
       {badge_cell}
     </tr></table>
   </td></tr>
   <!-- body -->
   <tr><td style="padding:28px 32px;font:15px/1.6 {FONT};color:{INK}">
{body_html}
   </td></tr>
   <!-- footer -->
   <tr><td style="padding:0 32px 26px;font:13px/1.6 {FONT};color:{MUTED}">
     <hr style="border:none;border-top:1px solid {HAIRLINE};margin:0 0 16px">
     Thank you,<br><strong style="color:{INK}">{BRAND_NAME} Team</strong>
     <p style="margin:14px 0 0;font-size:12px;color:{MUTED}">
       This is an automated email. Please do not reply.
     </p>
   </td></tr>
   <tr><td style="background:#F8FAFC;border-top:1px solid {HAIRLINE};padding:12px 32px">
     <table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
       <td width="28" height="28" align="center" valign="middle" bgcolor="{BLUE}"
           style="width:28px;height:28px;background:{BLUE};border-radius:6px;
                  font:400 14px {FONT};color:#FFFFFF;line-height:28px">&#128274;&#65038;</td>
       <td valign="middle" style="padding-left:12px;font:12px {FONT};color:{MUTED}">
         For assistance, contact your system administrator.
       </td>
     </tr></table>
   </td></tr>
  </table>
 </td></tr>
</table>
</body></html>"""


def _button(url: str, label: str, *, space_above: int = 28, space_below: int = 28) -> str:
    return f"""
     <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
       <tr><td height="{space_above}" style="height:{space_above}px;line-height:{space_above}px;font-size:0">&nbsp;</td></tr>
       <tr><td align="center">
         <table role="presentation" cellpadding="0" cellspacing="0" border="0">
           <tr><td align="center" bgcolor="{BLUE}"
                   style="border-radius:6px;padding:14px 32px">
             <a href="{escape(url, quote=True)}"
                style="font:600 15px {FONT};color:#FFFFFF;text-decoration:none;
                       display:inline-block;line-height:1">{escape(label)}</a>
           </td></tr>
         </table>
       </td></tr>
       <tr><td height="{space_below}" style="height:{space_below}px;line-height:{space_below}px;font-size:0">&nbsp;</td></tr>
     </table>"""


def wrap(*, title: str, body_html: str, badge: str = "") -> str:
    return _shell(title=title, body_html=body_html, badge=badge)


def message(*, title: str, heading: str, paragraphs: list[str],
            action: tuple[str, str] | None = None,
            footnote: str = "", badge: str = "") -> tuple[str, str]:
    body = [f'<p style="margin:0 0 16px;font-size:20px;font-weight:600;'
            f'color:{INK}">{escape(heading)}</p>']
    for para in paragraphs:
        body.append(f'<p style="margin:0 0 12px">{escape(para)}</p>')
    text_lines = [heading, "", *paragraphs]
    if action:
        label, url = action
        body.append(_button(url, label))
        body.append(
            f'<p style="margin:0 0 6px;font-size:13px;color:{MUTED}">'
            "If the button doesn't work, copy and paste this URL into your browser:</p>"
            f'<p style="margin:0 0 16px;padding:10px 12px;background:#F1F5F9;'
            f'border:1px solid {HAIRLINE};border-radius:4px;'
            'font:12px/1.5 Consolas,Menlo,monospace;word-break:break-all">'
            f'<a href="{escape(url, quote=True)}" style="color:{BLUE};'
            f'text-decoration:none">{escape(url)}</a></p>'
        )
        text_lines += ["", f"{label}: {url}"]
    if footnote:
        body.append(f'<p style="margin:0;font-size:13px;color:{MUTED}">{escape(footnote)}</p>')
        text_lines += ["", footnote]
    text_lines += ["", f"— {BRAND_NAME} (automated message, please do not reply)"]
    joined_html = "\n".join(body)
    joined_text = "\n".join(text_lines)
    return _shell(title=title, body_html=joined_html, badge=badge), joined_text


def password_reset(*, recipient_name: str, reset_url: str, ttl_minutes: int = 60,
                   badge: str = "") -> tuple[str, str, str]:
    subject = f"Reset your {BRAND_NAME} password"
    name = recipient_name.strip() or "there"
    body = f"""
     <p style="margin:0 0 16px;font-size:20px;font-weight:600;color:{INK}">Hello {escape(name)},</p>
     <p style="margin:0 0 8px">We received a request to reset the password for your
        {BRAND_NAME} account.</p>
     <p style="margin:0">Click the button below to create a new password.</p>
     {_button(reset_url, "Reset Password")}
     <p style="margin:0 0 16px;color:{MUTED};font-size:13px">
       This password reset link is valid for {ttl_minutes} minutes and can be used only once.
     </p>
     <p style="margin:0 0 6px;font-size:13px;color:{MUTED}">
       If the button doesn't work, copy and paste this URL into your browser:
     </p>
     <p style="margin:0 0 20px;padding:10px 12px;background:#F1F5F9;border:1px solid {HAIRLINE};
               border-radius:4px;font:12px/1.5 Consolas,Menlo,monospace;word-break:break-all">
       <a href="{escape(reset_url, quote=True)}" style="color:{BLUE};text-decoration:none">{escape(reset_url)}</a>
     </p>
     <p style="margin:0;font-size:13px;color:{MUTED}">
       If you did not request a password reset, you can safely ignore this email.
       No changes will be made to your account.
     </p>"""
    text = (
        f"Hello {name},\n\n"
        f"We received a request to reset the password for your {BRAND_NAME} account.\n\n"
        f"Reset link (valid for {ttl_minutes} minutes, single use):\n{reset_url}\n\n"
        "If you did not request a password reset, you can safely ignore this email. "
        "No changes will be made to your account.\n\n"
        f"— {BRAND_NAME} Team (automated message, please do not reply)\n"
    )
    return subject, _shell(title=subject, body_html=body, badge=badge), text


def inline_images() -> list[tuple[str, str, bytes]]:
    return []
