"""Email the start notice and the digest to one fixed address through Cloudflare. Nothing else is sent."""
import base64
import json

class MailError(Exception):
    pass

def send(token, account, transport, email, subject, path=None, text=None):
    """Return 'delivered' or 'queued'."""
    body = {"from": email["from"], "to": email["to"], "subject": subject, "text": text}
    if path:
        content = path.read_bytes()
        body["text"] = content.decode()
        body["attachments"] = [{"content": base64.b64encode(content).decode(), "filename": path.name,
                                "type": "text/markdown", "disposition": "attachment"}]
    try:
        status, _, raw = transport(
            "POST", f"https://api.cloudflare.com/client/v4/accounts/{account}/email/sending/send",
            {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, json.dumps(body).encode(), 60)
        answer = json.loads(raw)
    except (TimeoutError, ConnectionError, ValueError) as e:
        raise MailError(f"no usable answer ({type(e).__name__})") from e
    if status != 200 or not answer.get("success"):
        codes = [e.get("code") for e in answer.get("errors") or []]
        raise MailError(f"HTTP {status}, codes {codes}")
    for state in ("delivered", "queued"):
        if (answer.get("result") or {}).get(state):
            return state
    raise MailError("the address bounced or is suppressed")
