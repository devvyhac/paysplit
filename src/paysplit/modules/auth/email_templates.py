# ruff: noqa: E501
"""HTML and plain-text bodies for authentication emails."""

from __future__ import annotations

import html


def render_verify_email(
    *,
    first_name: str,
    verify_url: str,
    code: str,
    ttl_minutes: int,
) -> tuple[str, str]:
    """Return (html, text) for the verification email containing both the link and the code."""
    name = html.escape(first_name)
    url = html.escape(verify_url, quote=True)
    digit_cells = "".join(
        f'<td style="width:40px;height:52px;margin:0 3px;background:#f1f5f9;border:1px solid #e2e8f0;'
        f"border-radius:10px;text-align:center;font-family:'SF Mono',Menlo,Consolas,monospace;"
        f'font-size:26px;font-weight:700;color:#0f172a;">{html.escape(d)}</td>'
        f'<td style="width:6px;"></td>'
        for d in code
    )
    body = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Verify your PaySplit email</title>
</head>
<body style="margin:0;padding:0;background:#f8fafc;">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;">
Your PaySplit verification code is {html.escape(code)}.
</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f8fafc;padding:32px 12px;">
<tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:520px;background:#ffffff;border-radius:16px;border:1px solid #e2e8f0;overflow:hidden;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
<tr><td style="background:linear-gradient(135deg,#4f46e5,#7c3aed);background-color:#4f46e5;padding:28px 32px;">
<span style="font-size:22px;font-weight:800;letter-spacing:-0.5px;color:#ffffff;">PaySplit</span>
</td></tr>
<tr><td style="padding:32px 32px 8px 32px;">
<h1 style="margin:0 0 12px 0;font-size:22px;line-height:1.3;color:#0f172a;">Verify your email address</h1>
<p style="margin:0;font-size:15px;line-height:1.6;color:#475569;">
Hi {name}, welcome to PaySplit. Confirm your email to finish setting up your account.
</p>
</td></tr>
<tr><td align="center" style="padding:24px 32px 8px 32px;">
<a href="{url}" style="display:inline-block;background-color:#4f46e5;color:#ffffff;text-decoration:none;font-size:15px;font-weight:600;padding:14px 32px;border-radius:10px;">Verify email</a>
</td></tr>
<tr><td style="padding:24px 32px 0 32px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
<td style="border-top:1px solid #e2e8f0;font-size:0;line-height:0;">&nbsp;</td>
<td style="width:1%;white-space:nowrap;padding:0 12px;font-size:12px;color:#94a3b8;text-transform:uppercase;letter-spacing:1px;">or use a code</td>
<td style="border-top:1px solid #e2e8f0;font-size:0;line-height:0;">&nbsp;</td>
</tr></table>
</td></tr>
<tr><td align="center" style="padding:20px 32px 4px 32px;">
<table role="presentation" cellpadding="0" cellspacing="0"><tr>{digit_cells}</tr></table>
</td></tr>
<tr><td style="padding:12px 32px 32px 32px;">
<p style="margin:0;text-align:center;font-size:13px;line-height:1.6;color:#64748b;">
Enter this code in the app. It expires in {ttl_minutes} minutes.
</p>
</td></tr>
<tr><td style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:20px 32px;">
<p style="margin:0;font-size:12px;line-height:1.6;color:#94a3b8;">
If you didn't create a PaySplit account, you can safely ignore this email. Never share this code with anyone.
</p>
<p style="margin:8px 0 0 0;font-size:12px;line-height:1.6;color:#94a3b8;word-break:break-all;">
Button not working? Paste this link into your browser:<br>{url}
</p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>"""
    text = (
        f"Hi {first_name}, your PaySplit verification code is {code} "
        f"(expires in {ttl_minutes} minutes). Or verify your PaySplit email: {verify_url}"
    )
    return body, text
