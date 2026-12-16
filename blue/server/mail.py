"""Blue's email: the Gmail tools, who counts as Alex, and the auto-reply loop.

Moved out of bluetools.py on 2026-12-15 (it was ~1,850 of its lines). The
bodies are the same; what changed is where they find what they share with
the rest of Blue. Following blue/server/tool_handlers.py, everything that
belongs to bluetools - the Gmail service, the model call, execute_tool, the
vision queue, the tool list - is read as `bt.<name>` when it is used, never
imported by name, so a test that replaces bt.get_gmail_service still
replaces it here, and /chat/eyes rebinding bt._vision_queue is still seen.

bluetools imports the names below back, so `bt._execute_send_gmail`,
`bt.BLUE_OWNER_ADDRESSES` and the rest keep working for its own callers,
the routes and the tests. A test that wants to change what THIS code calls
(the owner check, the outbound handler) has to patch it here, on
blue.server.mail: patching the copy on bt no longer reaches it.

This is the privilege boundary for mail. _email_sender_is_owner decides
whether a message may make Blue act as Alex - send mail, control the house -
so a change here is a change to who can do that.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import getaddresses
from typing import Any, Dict, List, Optional

from blue import household as _household
from blue.logs import swallowed as _swallowed

# ===== GMAIL TOOLS =====


def _execute_read_gmail(args: Dict[str, Any]) -> str:
    """Read and search Gmail messages"""
    if not bt.GMAIL_AVAILABLE:
        return json.dumps({
            "error": "Gmail libraries not installed. Install with: pip install google-auth google-auth-oauthlib google-api-python-client",
            "success": False
        })

    try:
        service = bt.get_gmail_service()
        query = args.get("query", "")
        max_results = args.get("max_results", 10)
        include_body = args.get("include_body", True)

        # Search for messages
        results = service.users().messages().list(
            userId='me',
            q=query,
            maxResults=max_results
        ).execute()

        messages = results.get('messages', [])

        if not messages:
            return json.dumps({
                "emails": [],
                "count": 0,
                "message": "No emails found matching the criteria",
                "success": True,
                "note": "EMAIL ACCESS SUCCESSFUL! The inbox was checked but no emails matched your search. This is REAL data."
            })

        email_list = []
        for msg in messages:
            msg_data = service.users().messages().get(
                userId='me',
                id=msg['id'],
                format='full'
            ).execute()

            # Extract headers
            headers = msg_data['payload']['headers']
            subject = next((h['value'] for h in headers if h['name'].lower() == 'subject'), 'No Subject')
            sender = next((h['value'] for h in headers if h['name'].lower() == 'from'), 'Unknown')
            date = next((h['value'] for h in headers if h['name'].lower() == 'date'), '')
            to = next((h['value'] for h in headers if h['name'].lower() == 'to'), '')

            email_info = {
                "id": msg['id'],
                "subject": subject,
                "from": sender,
                "to": to,
                "date": date,
                "snippet": msg_data.get('snippet', '')
            }

            # Extract body if requested
            if include_body:
                body = ""
                if 'parts' in msg_data['payload']:
                    for part in msg_data['payload']['parts']:
                        if part['mimeType'] == 'text/plain' and 'data' in part['body']:
                            body = base64.urlsafe_b64decode(part['body']['data']).decode('utf-8')
                            break
                elif 'body' in msg_data['payload'] and 'data' in msg_data['payload']['body']:
                    body = base64.urlsafe_b64decode(msg_data['payload']['body']['data']).decode('utf-8')

                email_info['body'] = body

            email_list.append(email_info)

        return json.dumps({
            "emails": email_list,
            "count": len(email_list),
            "query": query if query else "recent emails",
            "success": True,
            "note": "EMAIL ACCESS SUCCESSFUL! The emails above are REAL data from the Gmail inbox. Present this information to the user."
        }, indent=2)

    except Exception as e:
        return json.dumps({
            "error": f"Failed to read Gmail: {str(e)}",
            "success": False
        })


# ================================================================================
# AUTO-REPLY CONSTANTS & HELPERS
# ================================================================================

# Every email Blue writes is BCC'd here so the user has an audit copy in
# their inbox of everything that went out under their name. "bcc_email" in
# data/household.json.
BLUE_BCC_EMAIL = _household.bcc_email()

# Gmail label applied to inbound messages after Blue has answered them, so
# the auto-reply loop never replies to the same email twice.
BLUE_REPLIED_LABEL = "BlueReplied"

def _ensure_blue_bcc(bcc: str) -> str:
    """Combine a user-supplied BCC list with the always-BCC address (deduped)."""
    if not BLUE_BCC_EMAIL:
        return bcc or ""
    if not bcc:
        return BLUE_BCC_EMAIL
    already = re.search(r"(?<![\w.+-])" + re.escape(BLUE_BCC_EMAIL) + r"(?![\w-])",
                        bcc, re.IGNORECASE)
    if already:
        return bcc
    return bcc.rstrip(", ").rstrip() + ", " + BLUE_BCC_EMAIL


# Reserved-for-examples domains (RFC 2606) and the like: never a real person.
_PLACEHOLDER_ADDRESS_RE = re.compile(
    r"@(?:[\w-]+\.)*example\.(?:com|org|net)$|\.(?:example|test|invalid|localhost)$",
    re.I)


def _owner_addresses_list() -> List[str]:
    try:
        return [a for a in sorted(BLUE_OWNER_ADDRESSES) if "@" in a]
    except Exception:
        return []


def _execute_send_gmail(args: Dict[str, Any]) -> str:
    """Send an email via Gmail with optional attachments"""
    if not bt.GMAIL_AVAILABLE:
        return json.dumps({
            "error": "Gmail libraries not installed. Install with: pip install google-auth google-auth-oauthlib google-api-python-client",
            "success": False
        })

    # Before any Gmail call. On 2026-08-12 a forced send filled `to` with the
    # invented alex.levant@example.com; Gmail accepted it, the tool reported
    # success, and a week later Blue gave it as Alex's address.
    to = str(args.get("to", "") or "")
    if to.strip().lower() in {"me", "myself", "alex", "alex levant"}:
        to = _owner_addresses_list()[0] if _owner_addresses_list() else to
        args = {**args, "to": to}
    # getaddresses handles "Alex Levant <alex.levant@example.com>"; a bare
    # split left "<…>" and the anchored pattern missed it.
    _addrs = [a.strip().strip(".<>()\"' ")
              for _, a in getaddresses([to, str(args.get("cc", "") or ""),
                                        str(args.get("bcc", "") or "")])]
    _placeholder = [a for a in _addrs if a and _PLACEHOLDER_ADDRESS_RE.search(a)]
    if _placeholder:
        return json.dumps({
            "success": False,
            "error": f"Refused: {', '.join(_placeholder)} is a placeholder address, "
                     "not a real recipient. Ask the user who it should go to.",
        })

    try:
        service = bt.get_gmail_service()

        to = args.get("to", "")
        subject = args.get("subject", "")
        body = args.get("body", "")
        cc = args.get("cc", "")
        # Always BCC the user so they keep a copy of everything Blue sends.
        bcc = _ensure_blue_bcc(args.get("bcc", ""))
        attachments = args.get("attachments", [])  # NEW: List of file paths

        if not to or not subject:
            return json.dumps({
                "error": "Missing required email information. Need: recipient email address (name@domain.com) and subject. Please ask user to provide both.",
                "missing_to": not to,
                "missing_subject": not subject,
                "success": False,
                "instruction": "Tell the user you need their email address or subject line. Example: 'I need the recipient's email address to send this message.'"
            })

        # Create message
        message = MIMEMultipart()
        message['To'] = to
        message['Subject'] = subject

        if cc:
            message['Cc'] = cc
        if bcc:
            message['Bcc'] = bcc

        # Add body
        message.attach(MIMEText(body, 'plain'))

        # Process attachments
        attached_files = []
        attachment_errors = []

        if attachments:
            print(f"   [ATTACH] Processing {len(attachments)} attachment(s)")

            for file_path in attachments:
                try:
                    # Normalize path
                    file_path = file_path.strip()

                    # Check if file exists
                    if not os.path.exists(file_path):
                        # Try in documents folder
                        doc_path = os.path.join(str(bt.UPLOAD_FOLDER), file_path)
                        if os.path.exists(doc_path):
                            file_path = doc_path
                        else:
                            # Also try DOCUMENTS_FOLDER
                            doc_path2 = os.path.join(bt.DOCUMENTS_FOLDER, file_path)
                            if os.path.exists(doc_path2):
                                file_path = doc_path2
                            else:
                                attachment_errors.append(f"File not found: {file_path}")
                                print(f"   [ATTACH-ERROR] File not found: {file_path}")
                                continue

                    # Check file size (limit to 25MB - Gmail limit)
                    file_size = os.path.getsize(file_path)
                    max_size = 25 * 1024 * 1024  # 25MB in bytes

                    if file_size > max_size:
                        attachment_errors.append(f"File too large: {os.path.basename(file_path)} ({file_size / (1024*1024):.1f}MB > 25MB)")
                        print(f"   [ATTACH-ERROR] File too large: {file_path}")
                        continue

                    # Get filename
                    filename = os.path.basename(file_path)

                    # Guess MIME type
                    mime_type, _ = mimetypes.guess_type(file_path)
                    if mime_type is None:
                        mime_type = 'application/octet-stream'

                    # Split MIME type
                    main_type, sub_type = mime_type.split('/', 1)

                    # Read file and attach
                    with open(file_path, 'rb') as f:
                        file_data = f.read()

                    # Create attachment
                    attachment = MIMEBase(main_type, sub_type)
                    attachment.set_payload(file_data)
                    encoders.encode_base64(attachment)
                    attachment.add_header('Content-Disposition', f'attachment; filename={filename}')

                    # Attach to message
                    message.attach(attachment)

                    attached_files.append({
                        'filename': filename,
                        'size': file_size,
                        'type': mime_type
                    })
                    print(f"   [ATTACH-OK] Attached: {filename} ({file_size / 1024:.1f}KB)")

                except Exception as e:
                    error_msg = f"Error attaching {os.path.basename(file_path) if file_path else 'file'}: {str(e)}"
                    attachment_errors.append(error_msg)
                    print(f"   [ATTACH-ERROR] {error_msg}")

        # Encode message
        raw_message = base64.urlsafe_b64encode(message.as_bytes()).decode('utf-8')

        # Send message
        sent_message = service.users().messages().send(
            userId='me',
            body={'raw': raw_message}
        ).execute()

        # Build result
        result = {
            "message_id": sent_message['id'],
            "to": to,
            "subject": subject,
            "success": True,
            "message": f"✅ Email sent successfully to {to}",
            "confirmation": f"Email delivered to {to} with subject '{subject}'",
            "note": "EMAIL SENT SUCCESSFULLY! You MUST confirm this to the user by saying 'I sent the email to [address]' or similar."
        }

        # Add attachment info
        if attached_files:
            result['attachments'] = attached_files
            result['attachments_count'] = len(attached_files)
            result['message'] += f" with {len(attached_files)} attachment(s)"
            result['note'] += f" ATTACHMENTS: {', '.join([f['filename'] for f in attached_files])}"

        if attachment_errors:
            result['attachment_errors'] = attachment_errors
            result['warning'] = f"Email sent but {len(attachment_errors)} attachment(s) failed"

        return json.dumps(result, indent=2)

    except Exception as e:
        return json.dumps({
            "error": f"Failed to send email: {str(e)}",
            "success": False
        })


def _execute_email_snapshot(args: Dict[str, Any]) -> str:
    """Composite 'see it and send it': take a BRAND NEW camera photo and email
    it as an attachment from Blue's own Gmail. One deterministic call — the
    local model can't be trusted to chain capture_camera then send_gmail.
    No recipient means Alex ('email me what you see')."""
    import datetime as _dt

    # 1) Capture. This also queues the frame in _vision_queue, so Blue sees
    #    (and can describe) exactly the photo he just mailed.
    capture_raw = bt.capture_camera_image(
        look=args.get("look"),
        zoom=args.get("zoom"),
        zoom_region=args.get("zoom_region") or "center",
    )
    try:
        capture = json.loads(capture_raw)
    except (TypeError, ValueError):
        capture = {"success": False, "error": "Unreadable capture result."}
    if not capture.get("success"):
        return json.dumps({
            "success": False,
            "error": f"Could not take the snapshot: {capture.get('error', 'camera unavailable')}",
            "_instruction": ("The camera shot failed, so NO email was sent. "
                             "Tell the user you couldn't take the photo right now."),
        })
    filepath = capture.get("filepath")

    # 2) Resolve the recipient: an address passes through, a contact name goes
    #    through the address book, and a confident answer is required — Blue
    #    must never guess and mail a stranger a photo of the house.
    to = (args.get("to") or "").strip()
    if to and "@" not in to:
        resolved = None
        if bt.ENHANCED_TOOLS_AVAILABLE:
            try:
                resolved = bt.ContactManager.resolve_email(to)
            except Exception as e:
                print(f"   [SNAPSHOT] contact resolve error for {to!r}: {e}")
        if not resolved:
            return json.dumps({
                "success": False,
                "error": f"No email address on file for '{to}'.",
                "photo_saved": filepath,
                "_instruction": (f"You took the photo (it follows in the next message) but you "
                                 f"don't have an email address for {to}, so nothing was sent. "
                                 f"Ask the user for the address."),
            })
        print(f"   [SNAPSHOT] resolved recipient {to!r} -> {resolved}")
        to = resolved
    if not to:
        to = BLUE_BCC_EMAIL  # Alex's personal gmail — the "email it to me" default

    # 3) Mail it, photo attached.
    now_word = _dt.datetime.now().strftime("%B %d, %Y at %I:%M %p")
    view = capture.get("view") or {}
    view_bits = []
    if view.get("look"):
        view_bits.append("head centered" if view["look"] == "center"
                         else f"head turned {view['look']}")
    try:
        if float(view.get("zoom") or 1) > 1.01:
            view_bits.append(f"{float(view['zoom']):g}x zoom on the {view.get('zoom_region') or 'center'}")
    except (TypeError, ValueError):
        pass
    view_note = (" (" + ", ".join(view_bits) + ")") if view_bits else ""

    note = (args.get("note") or "").strip()
    subject = (args.get("subject") or "").strip() or f"Snapshot from Blue \U0001F4F7 {now_word}"
    body_lines = [f"Hi! Here's what I'm seeing right now — taken {now_word}{view_note}."]
    if note:
        body_lines += ["", note]
    body_lines += ["", "— Blue"]

    send_raw = _execute_send_gmail({
        "to": to,
        "subject": subject,
        "body": "\n".join(body_lines),
        "attachments": [filepath],
    })
    try:
        send_res = json.loads(send_raw)
    except (TypeError, ValueError):
        send_res = {"success": False, "error": "Unreadable send result."}

    if not send_res.get("success"):
        return json.dumps({
            "success": False,
            "error": f"Photo captured but the email failed: {send_res.get('error', 'unknown error')}",
            "photo_saved": filepath,
            "_instruction": ("You took the photo but could NOT send the email. Tell the user "
                             "the email failed — do not claim it was sent."),
        })
    if send_res.get("attachment_errors"):
        # The message went out but WITHOUT the photo — never claim delivery.
        return json.dumps({
            "success": False,
            "error": f"Email sent but the photo failed to attach: {'; '.join(send_res['attachment_errors'])}",
            "photo_saved": filepath,
            "_instruction": ("An email went out but the photo could not be attached. "
                             "Tell the user plainly so they don't wait for a photo."),
        })

    print(f"   [SNAPSHOT] \U0001F4E7 Snapshot emailed to {to}")
    return json.dumps({
        "success": True,
        "message": f"\U0001F4F7\U0001F4E7 Snapshot taken and emailed to {to}",
        "to": to,
        "subject": subject,
        "filename": capture.get("filename"),
        "filepath": filepath,
        "view": view or None,
        "_instruction": (
            f"You just took a fresh photo and emailed it to {to} from your own Gmail — "
            "this is DONE. The photo follows in the next message: confirm you sent it and "
            "briefly describe what's in it. Do NOT call send_gmail or capture_camera again."
        ),
    })


def _execute_reply_gmail(args: Dict[str, Any]) -> str:
    """Reply to Gmail messages"""
    if not bt.GMAIL_AVAILABLE:
        return json.dumps({
            "error": "Gmail libraries not installed. Install with: pip install google-auth google-auth-oauthlib google-api-python-client",
            "success": False
        })

    try:
        service = bt.get_gmail_service()

        query = args.get("query", "")
        reply_body = args.get("reply_body", "")
        reply_all = args.get("reply_all", False)
        max_replies = min(args.get("max_replies", 10), 50)  # Cap at 50

        if not query or not reply_body:
            return json.dumps({
                "error": "Missing required fields: 'query' and 'reply_body' are required",
                "success": False
            })

        # Search for messages to reply to
        results = service.users().messages().list(
            userId='me',
            q=query,
            maxResults=max_replies if reply_all else 1
        ).execute()

        messages = results.get('messages', [])

        if not messages:
            return json.dumps({
                "success": True,
                "replies_sent": 0,
                "message": f"No emails found matching query: {query}",
                "query": query
            })

        replies_sent = []
        errors = []

        # Reply to each message
        for msg in messages:
            try:
                # Get the original message details
                msg_data = service.users().messages().get(
                    userId='me',
                    id=msg['id'],
                    format='full'
                ).execute()

                # Extract headers
                headers = msg_data['payload']['headers']
                original_subject = next((h['value'] for h in headers if h['name'].lower() == 'subject'), 'No Subject')
                original_from = next((h['value'] for h in headers if h['name'].lower() == 'from'), '')
                original_to = next((h['value'] for h in headers if h['name'].lower() == 'to'), '')
                message_id_header = next((h['value'] for h in headers if h['name'].lower() == 'message-id'), '')

                # Extract email body content
                email_body = ""
                if 'parts' in msg_data['payload']:
                    for part in msg_data['payload']['parts']:
                        if part['mimeType'] == 'text/plain' and 'data' in part['body']:
                            email_body = base64.urlsafe_b64decode(part['body']['data']).decode('utf-8')
                            break
                elif 'body' in msg_data['payload'] and 'data' in msg_data['payload']['body']:
                    email_body = base64.urlsafe_b64decode(msg_data['payload']['body']['data']).decode('utf-8')

                # Extract email address from "Name <email@domain.com>" format
                import re
                email_match = re.search(r'<(.+?)>', original_from)
                reply_to = email_match.group(1) if email_match else original_from

                # Create reply subject (add Re: if not already there)
                reply_subject = original_subject if original_subject.startswith('Re:') else f"Re: {original_subject}"

                # Create reply message
                reply_message = MIMEMultipart()
                reply_message['To'] = reply_to
                reply_message['Subject'] = reply_subject
                reply_message['Bcc'] = _ensure_blue_bcc(args.get("bcc", ""))
                reply_message['In-Reply-To'] = message_id_header
                reply_message['References'] = message_id_header

                # Add reply body
                reply_message.attach(MIMEText(reply_body, 'plain'))

                # Encode and send
                raw_message = base64.urlsafe_b64encode(reply_message.as_bytes()).decode('utf-8')

                sent_message = service.users().messages().send(
                    userId='me',
                    body={
                        'raw': raw_message,
                        'threadId': msg_data.get('threadId')  # Keep in same thread
                    }
                ).execute()

                # Once Blue has responded, mark the original as read so it
                # stops showing as a new email in the inbox.
                try:
                    service.users().messages().modify(
                        userId='me',
                        id=msg['id'],
                        body={'removeLabelIds': ['UNREAD']},
                    ).execute()
                except Exception as e:
                    print(f"   [WARN] could not mark {msg['id']} as read: {e}")

                replies_sent.append({
                    "original_subject": original_subject,
                    "original_body": email_body[:500] + "..." if len(email_body) > 500 else email_body,  # Include truncated body
                    "replied_to": reply_to,
                    "reply_id": sent_message['id'],
                    "reply_sent": reply_body
                })

                print(f"   [OK] Replied to: {original_subject} (from {reply_to})")

            except Exception as e:
                errors.append({
                    "message_id": msg['id'],
                    "error": str(e)
                })
                print(f"   [ERROR] Failed to reply to message {msg['id']}: {e}")

        return json.dumps({
            "success": True,
            "replies_sent": len(replies_sent),
            "query": query,
            "replies": replies_sent,
            "errors": errors if errors else None,
            "message": f"Successfully replied to {len(replies_sent)} email(s) matching '{query}'",
            "note": "REPLIES SENT SUCCESSFULLY! The replies have been delivered and threaded correctly."
        }, indent=2)

    except Exception as e:
        return json.dumps({
            "error": f"Failed to reply to emails: {str(e)}",
            "success": False
        })


# ================================================================================
# AUTO-REPLY: personal mail arriving at Blue's gmail inbox
# ================================================================================
#
# Blue has his own gmail account (BLUE_OWN_EMAIL). Anything in
# that inbox from a real person is, by definition, written to Blue — no
# greeting detector required. We just filter out:
#   • automated senders (no-reply, mailing lists, List-Unsubscribe headers)
#   • the OWNER's own addresses (so if Alex emails Blue from his personal
#     gmail or yorku address, Blue does not autonomously reply — that's
#     the chat channel, and a self-loop would be confusing)
#   • Promotions / Social / Updates / Forums categories (the gmail query
#     handles these)

# Blue's own gmail address — kept here for documentation/prompting; Blue's
# OAuth token decides which mailbox `userId='me'` actually points at.
BLUE_OWN_EMAIL = _household.blue_email()   # BLUE_OWN_EMAIL, else "blue_email"

_BLUE_SKIP_SENDER_RE = re.compile(
    r"(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|noreply|postmaster|"
    r"mailer[-_.]?daemon|notifications?@|alerts?@|newsletter@|news@|"
    r"marketing@|updates?@)",
    re.IGNORECASE,
)

# Addresses that should never trigger an autonomous reply. Empty by
# default: now that Blue has his own inbox, mail from Alex's other
# accounts (personal gmail, university) to that inbox is
# legitimate cross-account communication — that's the channel Alex uses
# to write to Blue. The BlueReplied label dedups so there's no infinite
# loop risk either way. Re-add specific addresses via the env var if a
# particular account starts forwarding receipts / noise that shouldn't
# get a reply.
BLUE_SELF_ADDRESSES = {
    a.strip().lower()
    for a in os.environ.get("BLUE_SELF_EMAILS", "").split(",")
    if a.strip()
}

# Fully-TRUSTED owner addresses. When a verified email comes from one of
# these, Blue gets the SAME full tool access he has in chat (send mail,
# control lights, set reminders, search the document library, …) instead
# of the read-only public-info whitelist used for everyone else. The list
# is "owner_emails" in data/household.json (Alex's personal gmail, York and
# Laurier). BLUE_OWNER_EMAILS REPLACES it (it does not extend it), so an
# override must list every address. No file: nobody is the owner by email.
BLUE_OWNER_ADDRESSES = _household.owner_emails()


_EMAIL_ADDR_RE = re.compile(r"[\w.+\-]+@[\w.\-]+\.\w+")


def _email_envelope_address(sender: str) -> str:
    """The address a From line is actually from, ignoring the display name.

    A display name can say anything, including somebody else's address:

        From: "owner@gmail.com" <attacker@example.com>

    Only the addr-spec counts. A From line carrying more than one address is
    not a shape legitimate mail arrives in here, so it yields nothing rather
    than a guess about which one is real.
    """
    try:
        parsed = getaddresses([sender or ""])
    except Exception:
        return ""
    if len(parsed) != 1:
        return ""
    return (parsed[0][1] or "").strip().lower()


# One `;`-separated clause of an Authentication-Results header, e.g.
#   dkim=pass header.i=@gmail.com header.s=20230601
#   dmarc=pass (p=NONE sp=QUARANTINE dis=NONE) header.from=gmail.com
_AUTH_RESULT_RE = re.compile(r"\b(dkim|dmarc)\s*=\s*(\w+)")
_AUTH_DOMAIN_RE = re.compile(r"\bheader\.(?:i|d|from)\s*=\s*@?([\w.\-]+)")


def _auth_vouches_for_domain(auth: str, domain: str) -> bool:
    """True when the stamp authenticates THIS domain, not merely some domain.

    A bare "dkim=pass" says only that the message was signed by whoever sent
    it — which an attacker's own domain satisfies honestly. What matters is
    which domain the stamp names, so the pass and the domain have to come
    from the same clause.

    Relaxed alignment is allowed: a stamp for `example.com` vouches for
    `mail.example.com`, the way DMARC treats a subdomain.
    """
    if not auth or not domain:
        return False
    domain = domain.lower().lstrip(".")
    for clause in auth.split(";"):
        results = _AUTH_RESULT_RE.findall(clause)
        if not any(result == "pass" for _method, result in results):
            continue
        for signed in _AUTH_DOMAIN_RE.findall(clause):
            signed = signed.lower().strip(".")
            if domain == signed or domain.endswith("." + signed):
                return True
    return False


def _email_sender_is_owner(headers: List[Dict[str, str]], sender: str) -> bool:
    """True only for mail genuinely from one of Alex's own addresses.

    This is a privilege boundary, not a courtesy: mail that passes here may
    make Blue send email as Alex, control the house and set reminders, so it
    has to survive a forged From line.

    Three things are required, and the first two were once enough:

    1. The addr-spec - NOT the display name - is an owner address. A display
       name is free text, so "owner@gmail.com" <attacker@example.com>
       used to satisfy the check on its own (found 2026-08-19).
    2. Gmail's Authentication-Results stamp is present and shows no failure.
       Gmail adds it to every inbound message; its absence means this did not
       arrive the way real mail does.
    3. The stamp authenticates the sender's OWN domain. A pass alone proves
       only that somebody signed the message, and an attacker's domain signs
       its own mail perfectly well.
    """
    addr = _email_envelope_address(sender)
    if addr not in BLUE_OWNER_ADDRESSES:
        return False
    auth = ""
    for h in headers or []:
        if (h.get('name', '') or '').lower() == 'authentication-results':
            auth += " " + ((h.get('value') or "").lower())
    if not auth:
        # No auth stamp at all — be conservative, don't elevate.
        return False
    if 'dkim=fail' in auth or 'dmarc=fail' in auth:
        return False
    if not _auth_vouches_for_domain(auth, addr.rpartition("@")[2]):
        print(f"   [AUTH] {addr} not elevated: the stamp does not authenticate "
              f"its domain")
        return False
    return True


def _should_skip_sender(sender: str, headers: List[Dict[str, str]] = None) -> bool:
    """Skip automated mail, marketing lists, no-reply senders, and the
    user's own addresses (any address in BLUE_SELF_ADDRESSES) so Blue
    never replies to mail he sent himself."""
    if not sender:
        return True
    # Exact-match each address found in the From field against the
    # self-address set so substrings like "not-owner@..." don't trip it.
    for found in _EMAIL_ADDR_RE.findall(sender):
        if found.lower() in BLUE_SELF_ADDRESSES:
            return True
    if _BLUE_SKIP_SENDER_RE.search(sender):
        return True
    if headers:
        for h in headers:
            name = h.get('name', '').lower()
            if name in ('list-unsubscribe', 'list-id', 'precedence', 'auto-submitted'):
                return True
    return False


def _get_or_create_blue_label(service) -> Optional[str]:
    """Return the Gmail label ID for BLUE_REPLIED_LABEL, creating it if needed."""
    try:
        labels = service.users().labels().list(userId='me').execute().get('labels', [])
        for lbl in labels:
            if lbl.get('name') == BLUE_REPLIED_LABEL:
                return lbl.get('id')
        created = service.users().labels().create(
            userId='me',
            body={
                'name': BLUE_REPLIED_LABEL,
                'labelListVisibility': 'labelShow',
                'messageListVisibility': 'show',
            },
        ).execute()
        return created.get('id')
    except Exception as e:
        print(f"   [AUTO-REPLY] could not get/create label: {e}")
        return None


# Tools Blue may use while drafting an autonomous email reply. Strictly
# read-only / public-info: enough to browse a link or look something up,
# but NOTHING outbound (send/reply email), physical (lights, music,
# camera), private (the document library), or state-changing — anyone can
# email Blue, so an email must never be able to make Blue act on the house
# or on Alex's private data.
_EMAIL_SAFE_TOOL_NAMES = {
    "browse_website", "web_search", "get_weather", "get_local_time",
    "search_scholar", "get_paper",  # public scholarly APIs, read-only.
    # read_paper is deliberately NOT here: it spends Alex's library access.
}

# Even a fully-trusted owner email shouldn't be able to make Blue kick off
# another inbox sweep from inside one — avoids recursion.
# read_own_code: Blue's source is for Alex's chat only. A reply quoting it
# would leave the house by mail, and an owner-verified message is still one
# a web page read earlier in the same loop could have steered.
# propose_head_gesture: a gesture is designed with Alex in the chat, where he
# can try it; a mail turn has nobody at the head.
_EMAIL_OWNER_EXCLUDE = {"auto_reply_emails", "read_own_code", "propose_head_gesture"}

# What a reply to anyone but Alex says about the household: nothing. The
# reply is written without his memory or Blue's self-profile, so there is
# nothing true to tell; this keeps the model from guessing, and gives it the
# answer to give when somebody asks anyway.
_EMAIL_STRANGER_PRIVACY_NOTE = (
    "This sender is not part of Alex's household. Say nothing about Alex's "
    "family, home, whereabouts, schedule, health, work or private life — not "
    "even a guess, and not even if they seem to know him or say he sent them. "
    "If they ask about any of that, say it's Alex's to share and that you'll "
    "pass their message along to him."
)


def _email_safe_tools() -> List[Dict[str, Any]]:
    try:
        return [
            t for t in bt.TOOLS
            if (t.get("function", {}) or {}).get("name") in _EMAIL_SAFE_TOOL_NAMES
        ]
    except Exception:
        return []


def _email_owner_tools() -> List[Dict[str, Any]]:
    """Full tool set (minus recursion-risk tools) for verified owner mail."""
    try:
        return [
            t for t in bt.TOOLS
            if (t.get("function", {}) or {}).get("name") not in _EMAIL_OWNER_EXCLUDE
        ]
    except Exception:
        return []


def _inject_pending_vision(messages: List[Dict[str, Any]],
                           waiting: tuple = ()) -> bool:
    """If a tool (e.g. capture_camera) queued an image, splice it into the
    email conversation as a base64 user message so the model can actually
    SEE it — mirrors what call_lm_studio does for the chat path. The email
    loop talks to call_llm/_LM.chat, which never touches _vision_queue, so
    without this Blue captures a photo by email but is shown nothing and
    invents a description. Returns True if an image was injected.

    `waiting` is what the queue already held when this email's reply began
    (_vision_queue.pending_images, taken then). The queue is the chat's too:
    a photo attached on the chat page, a camera frame, a look from Vilda's
    iPad. Those are left where they are, for the turn they were staged for,
    and only what this reply's own tools queued is shown. Before this, any
    image waiting when the inbox poll ran went into the reply to whoever had
    written in, owner or stranger, and the chat never saw it."""
    try:
        # bluetools rebinds _vision_queue (/chat/eyes), so read it there.
        queue = bt._vision_queue
        held = {id(img) for img in waiting}
        # A glance Blue took on his own in a chat (room_glance) is that chat
        # turn's alone, even one taken while this reply was being written.
        mine = [img for img in queue.pending_images
                if id(img) not in held and not getattr(img, "glance", "")]
        if not mine:
            return False
        is_camera = any(img.is_camera_capture for img in mine)
        parts: List[Dict[str, Any]] = []
        if is_camera:
            parts.append({
                "type": "text",
                "text": (
                    "[CAMERA IMAGE: Describe what you ACTUALLY see — who, what, "
                    "where, objects, lighting. Be specific and accurate, describe "
                    "only what's visible, then answer the sender's question.]"
                ),
            })
        else:
            parts.append({"type": "text", "text": "[Images to analyze:]"})
        for img in mine:
            label = "[Your current view:]" if img.is_camera_capture else f"Image: {img.filename}"
            parts.append({"type": "text", "text": f"\n{label}"})
            encoded = bt.encode_image_to_base64(img.filepath)
            if encoded:
                parts.append(encoded)
            else:
                print(f"   [AUTO-REPLY] vision: failed to encode {img.filename}")
        messages.append({"role": "user", "content": parts})
        print(f"   [AUTO-REPLY] injected {len(mine)} vision image(s)")
        shown = {id(img) for img in mine}
        for img in mine:
            queue.viewed_images.add(img.hash)
        queue.pending_images = [
            img for img in queue.pending_images if id(img) not in shown]
        return True
    except Exception as e:
        print(f"   [AUTO-REPLY] vision injection error: {e}")
        return False


# When the OWNER emails Blue asking him to email a third party ("email Stella
# and tell her ..."), the reply loop is framed as "answer the sender", so the
# local model just writes the message back to Alex instead of calling
# send_gmail to Stella. Detect that intent deterministically and actually send.
_OUTBOUND_SEND_RE = re.compile(
    r"\b(?:"
    r"(?:send|write|shoot|fire\s+off)\s+(?:an?\s+)?(?:email|message|note|reply)\s+to\s+(?P<n1>[A-Za-z][A-Za-z.'-]*)"
    r"|(?:email|message|write\s+to|reach\s+out\s+to|get\s+in\s+touch\s+with)\s+(?P<n2>[A-Za-z][A-Za-z.'-]*)"
    r"|(?:tell|let|ask|remind)\s+(?P<n3>[A-Za-z][A-Za-z.'-]*)\s+(?:know|that|to\b|about)"
    r")",
    re.IGNORECASE,
)
# Pronouns / self-references that are never a third-party recipient.
_OUTBOUND_EXCLUDE_NAMES = {
    "me", "myself", "i", "you", "yourself", "us", "we", "them", "they",
    "him", "her", "he", "she", "blue", "everyone", "someone", "anybody",
    "somebody", "myself", "yours",
}


def _resolve_recipient_email(name: str, service) -> Optional[str]:
    """Map a first name / display name to an email address by looking at who
    has actually corresponded with Blue. Returns None if no confident match —
    callers must NOT guess, so Blue asks for the address instead of mailing a
    stranger."""
    name_n = (name or "").strip().lower()
    if not name_n:
        return None
    # Authoritative source first: Blue's own contacts database. Only fall back
    # to scanning Gmail history when the name isn't a known contact.
    if bt.ENHANCED_TOOLS_AVAILABLE:
        try:
            hit = bt.ContactManager.resolve_email(name)
            if hit:
                print(f"   [CONTACTS] resolved {name!r} -> {hit} (address book)")
                return hit
        except Exception as e:
            print(f"   [CONTACTS] resolve error for {name!r}: {e}")
    try:
        for q in (f'from:{name}', f'to:{name}'):
            resp = service.users().messages().list(
                userId='me', q=q, maxResults=5,
            ).execute()
            for ref in resp.get('messages', []):
                md = service.users().messages().get(
                    userId='me', id=ref['id'], format='metadata',
                    metadataHeaders=['From', 'To'],
                ).execute()
                for h in md.get('payload', {}).get('headers', []):
                    val = h.get('value', '') or ''
                    for mm in re.finditer(
                        r'(?:"?([^"<]*?)"?\s*)?<?([\w.+-]+@[\w.-]+\.\w+)>?', val
                    ):
                        disp = (mm.group(1) or '').strip().lower()
                        addr = mm.group(2).lower()
                        disp_tokens = set(re.findall(r"[a-z]+", disp))
                        if name_n in disp_tokens or name_n == addr.split('@')[0]:
                            return addr
    except Exception as e:
        print(f"   [AUTO-REPLY] recipient resolve error for {name!r}: {e}")
    return None


def _compose_outbound_email(recipient_name: str, owner_instruction: str) -> str:
    """Turn Alex's instruction ("tell her the girls are awake") into an actual
    warm email addressed TO the recipient, in Blue's voice."""
    sys_p = (
        "You are Blue, Alex's friendly robot companion. Alex has asked you to "
        f"send an email to {recipient_name}. Write that email directly TO "
        f"{recipient_name} in Blue's warm, natural voice, conveying what Alex "
        "wants said. Address them by name, keep it under 120 words, and sign "
        "it 'Blue'. Output ONLY the email body — no subject line, no headers."
    )
    usr_p = (
        f"Alex's instruction to you:\n{owner_instruction}\n\n"
        f"Write the email to {recipient_name} now."
    )
    res = bt.call_llm(
        [{"role": "system", "content": sys_p}, {"role": "user", "content": usr_p}],
        include_tools=False, temperature=0.7, max_tokens=300,
    )
    choices = (res or {}).get('choices') or []
    if not choices:
        return ""
    return ((choices[0].get('message') or {}).get('content') or "").strip()


def _maybe_handle_owner_outbound(body: str) -> Optional[str]:
    """If owner mail asks Blue to email a third party, resolve + send it and
    return a confirmation to reply to the owner with. Returns None when there's
    no outbound-send intent (fall through to a normal reply)."""
    m = _OUTBOUND_SEND_RE.search(body or "")
    if not m:
        return None
    name = (m.group('n1') or m.group('n2') or m.group('n3') or '').strip()
    if not name or name.lower() in _OUTBOUND_EXCLUDE_NAMES:
        return None

    try:
        service = bt.get_gmail_service()
    except Exception as e:
        print(f"   [AUTO-REPLY] outbound: no gmail service: {e}")
        return None

    recipient_email = _resolve_recipient_email(name, service)
    if not recipient_email:
        # An explicit address in the body is a fallback ("email Stella at x@y").
        am = re.search(r'[\w.+-]+@[\w.-]+\.\w+', body or "")
        if am:
            recipient_email = am.group(0)

    if not recipient_email:
        print(f"   [AUTO-REPLY] outbound: could not resolve recipient {name!r}")
        return (
            f"I'd love to pass that along to {name}, but I don't have an email "
            f"address for them yet. Send me their address and I'll fire it right "
            f"off.\n\nBlue"
        )

    blocked = set(BLUE_OWNER_ADDRESSES) | set(BLUE_SELF_ADDRESSES) | {
        (BLUE_OWN_EMAIL or "").lower()
    }
    if recipient_email.lower() in blocked:
        # The "recipient" is Alex or Blue himself — not a real third-party send.
        return None

    email_body = _compose_outbound_email(name, body) or body
    subject = f"A message from Alex"
    print(f"   [AUTO-REPLY] outbound send → {name} <{recipient_email}>")
    res = bt.execute_tool("send_gmail", {
        "to": recipient_email, "subject": subject, "body": email_body,
    })
    ok = False
    try:
        ok = bool(json.loads(res).get('success'))
    except Exception:
        ok = '"success": true' in (res or "").lower()

    if ok:
        return (
            f"Done — I've emailed {name} for you (and BCC'd you a copy). "
            f"Here's what I sent:\n\n\"{email_body}\"\n\nBlue"
        )
    return (
        f"I tried to email {name} but the send didn't go through. Want me to "
        f"try again?\n\nBlue"
    )


def _resolve_document_file(reference: str) -> Optional[tuple]:
    """Match a natural document reference ("the syllabus", "Pasquinelli",
    "Mark's substack post") to a real file in the library index. Returns
    (filename, existing_filepath) for the best match, or None if nothing
    matches confidently — callers must then ASK which document, never guess
    and attach the wrong file."""
    best = bt._resolve_document_entry(reference)
    if not best:
        return None
    filename = str(best.get('filename', '') or '')
    filepath = bt._existing_document_path(best)
    return (filename, filepath) if filename and filepath else None


def _maybe_handle_owner_attachment(body: str, reply_to: str) -> Optional[tuple]:
    """If owner mail asks Blue to send THEM a library document as an
    attachment, resolve the file and return (reply_body, [filepath]) so the
    auto-reply carries it. Returns None when there's no attachment intent.

    The auto-reply only goes back to the original sender, so this handles the
    'send me X' case; a request aimed at a third party falls through (we must
    not silently mail the file to the wrong person)."""
    bl = (body or "").lower()
    wants_attach = (
        'attach' in bl
        or 'a copy of' in bl
        or bool(re.search(
            r"\b(?:send|email|forward)\b[^.?!]*\b"
            r"(?:document|file|pdf|docx?|syllabus|paper|copy)\b", bl))
    )

    doc = _resolve_document_file(body)

    # "send me the <docname>" without the literal word 'attachment' is still an
    # attachment request — but only treat it as one when it actually names a
    # real library document, so "send me the weather" stays a normal reply.
    if not wants_attach:
        if doc and re.search(r"\b(?:send|email|forward)\b[^.?!]*\bme\b", bl):
            wants_attach = True
        else:
            return None

    # Directed at a third party ("email Stella the syllabus")? This reply path
    # can only answer the sender, so don't risk mailing the file to Alex when
    # he meant Stella — fall through to the normal handler.
    m = _OUTBOUND_SEND_RE.search(body or "")
    if m:
        nm = (m.group('n1') or m.group('n2') or m.group('n3') or '').strip().lower()
        if nm and nm not in _OUTBOUND_EXCLUDE_NAMES:
            return None

    if not doc:
        return (
            "Happy to send that over — which document did you mean? Tell me the "
            "file name and I'll attach it right away.\n\nBlue",
            [],
        )
    filename, filepath = doc
    print(f"   [AUTO-REPLY] attaching {filename} → {reply_to}")
    return (
        f"Here you go — I've attached {filename} for you.\n\nBlue",
        [filepath],
    )


# Substantive written outputs Blue can be asked to produce (vs. a chatty
# reply). Detected so they bypass the "under 150 words" reply prompt.
_COMPOSITION_OUTPUT_RE = re.compile(
    r"\b(critical\s+assessments?|assessments?|critiques?|critical\s+reviews?|"
    r"book\s+reviews?|literature\s+reviews?|review\s+essays?|essays?|"
    r"analys[ie]s|commentar(?:y|ies)|appraisals?|evaluations?|"
    r"reflection\s+pieces?|response\s+(?:papers?|essays?)|position\s+papers?|"
    r"think\s+pieces?)\b", re.I)
_COMPOSITION_VERB_RE = re.compile(
    r"\b(write|draft|compose|produce|prepare|put\s+together|give\s+me|"
    r"generate|craft|critically\s+assess|assess|critique)\b", re.I)


def _gather_owner_work_sources(query: str, pub_folders, max_total: int = 18) -> tuple:
    """Pull a BROAD spread of passages — several of the owner's own articles
    (scoped to his publications folder), plus a wider pass to surface the
    target text. Returns (formatted_passages, [filenames])."""
    try:
        from blue.tools.rag import search_expertise as _se
    except Exception:
        return "", []

    chunks, seen = [], set()

    def _add(rs):
        for r in rs or []:
            key = (r.get('filename'), r.get('chunk_index'))
            if key not in seen:
                seen.add(key)
                chunks.append(r)

    if pub_folders:
        try:
            _add(_se(query, max_chunks=14, max_per_doc=2, folders=pub_folders))
        except Exception as e:
            print(f"   [AUTO-REPLY] composition scoped search error: {e}")
    try:
        _add(_se(query, max_chunks=8, max_per_doc=2))
    except Exception:
        _swallowed()

    chunks = chunks[:max_total]
    if not chunks:
        return "", []
    formatted = [
        f"[{i}] [{r.get('filename', '?')}]\n{(r.get('content') or '')[:1000]}"
        for i, r in enumerate(chunks, 1)
    ]
    return "\n\n".join(formatted), sorted({r.get('filename', '?') for r in chunks})


def _maybe_handle_owner_composition(body: str) -> Optional[str]:
    """Owner asked Blue to WRITE something substantive (critical assessment,
    essay, review, analysis) drawing on his library. Gather broad source
    coverage — several of his articles, not one — and compose a real piece
    without the chatty 150-word reply limit. Returns the piece, or None to
    fall through to the normal reply path."""
    bl = (body or "").lower()
    m = _COMPOSITION_OUTPUT_RE.search(bl)
    if not m:
        return None
    output_type = m.group(1).strip()

    references_own = any(p in bl for p in bt._OWN_WORK_PHRASES)
    if not references_own and not _COMPOSITION_VERB_RE.search(bl):
        return None

    pub_folders = bt._infer_expertise_folders(body)
    # He explicitly wants HIS work but there's no publications folder to draw
    # from — let the normal path answer rather than fake scholarly depth.
    if references_own and not pub_folders:
        return None

    sources, filenames = _gather_owner_work_sources(body, pub_folders)
    if not sources:
        return None

    print(f"   [AUTO-REPLY] composing '{output_type}' from {len(filenames)} source doc(s): {filenames}")

    sys_p = (
        "You are Blue, Alex's thoughtful robot companion and intellectual "
        f"interlocutor. Alex has asked you to write a substantive {output_type}. "
        "Write in an intelligent, scholarly yet readable voice — make a real "
        "argument and engage critically rather than just summarizing. You MUST "
        "draw on and cite SEVERAL of the source passages below (refer to works "
        "by their [filename] or title), not just one: Alex has several relevant "
        "pieces and wants them brought to bear. Ground every claim about his "
        "work in the passages and never invent quotations. This is a considered "
        "piece — take the space you need (several paragraphs); do NOT keep it "
        "under 150 words. End by signing off as Blue."
    )
    usr_p = (
        f"Alex's request:\n{body}\n\n"
        f"Source passages from Alex's library (cite by [filename]):\n\n{sources}\n\n"
        f"Now write the {output_type}."
    )
    res = bt.call_llm(
        [{"role": "system", "content": sys_p}, {"role": "user", "content": usr_p}],
        include_tools=False, temperature=0.6, max_tokens=1800,
    )
    choices = (res or {}).get('choices') or []
    if not choices:
        return None
    # Neither reasoning nor a tool call written out as text is the piece. A
    # draft that was only that falls through to the normal reply path, which
    # strips the same, rather than mailing the markup signed "Blue".
    text = bt.strip_tool_markup(bt.strip_reasoning_tags(
        (choices[0].get('message') or {}).get('content') or "")).strip()
    if not text:
        return None
    if "blue" not in text[-40:].lower():
        text += "\n\nBlue"
    return text


def _build_email_reply(cand: Dict[str, Any]) -> tuple:
    """Produce (reply_body, attachment_paths) for one inbound email. Owner
    attachment + composition requests are handled deterministically (the
    model can't be trusted to actually attach, and the chatty reply prompt
    caps it at 150 words); everything else goes through the normal reply
    generator with no attachments."""
    headers = cand.get('headers') or []
    sender = cand.get('from', '')
    if _email_sender_is_owner(headers, sender):
        body = (cand.get('body') or cand.get('snippet') or '')[:2000]
        m = re.search(r'<(.+?)>', sender)
        reply_to = m.group(1) if m else sender
        att = _maybe_handle_owner_attachment(body, reply_to)
        if att is not None:
            return att
        # "Write this from my perspective / in my voice" — first-person piece
        # in Alex's voice, grounded in his publications. Checked before the
        # generic composition path since it's the more specific intent.
        if bt._wants_perspective_write(body):
            piece = bt._compose_in_alex_voice(body)
            if piece:
                return (f"Here's a piece in your voice:\n\n{piece}", [])
        composition = _maybe_handle_owner_composition(body)
        if composition:
            return composition, []
    # Reasoning that leaked into the text is not part of the reply, and
    # neither is a tool call written out as text; a draft that was only
    # either comes back empty and is skipped, not sent.
    return bt.strip_tool_markup(bt.strip_reasoning_tags(_generate_reply_for_email(cand))), []



def _email_preexecute_confident_tool(messages, executed, permitted, *,
                                     subject, body, skip) -> bool:
    """Run the tool the selector is sure about, before the model is asked.

    The local model is unreliable at calling tools inside the email loop -
    it narrates "done!" without ever emitting the call, which is why
    "set the lights to galaxy" worked in chat but not by email. So the same
    selector chat trusts runs first, and the model is told the work is
    already done so that it only has to confirm.

    `permitted` is the sender's authority and is asked before anything runs;
    an unauthorised tool is never executed here. `messages` and `executed`
    are added to in place.

    Returns True when the request was look-and-describe, which means the
    action loop should be skipped entirely.
    """
    # A "what do you see" request is look-and-describe: once the camera has
    # fired there is no follow-up action to take. When this is set we skip the
    # action-tool loop below and draft a text-only reply, so the model can't
    # wander off and call an unrelated house tool (e.g. turning the lights
    # "cool white") in response to a question that only asked Blue to look.
    vision_only_reply = False
    try:
        # The selector lives in bluetools; this was `"TOOL_SELECTOR" in
        # globals()` there, which here would ask this module and be False.
        sel = (bt.TOOL_SELECTOR.select_tool(f"{subject}. {body}")
               if hasattr(bt, "TOOL_SELECTOR") else None)
        prim = getattr(sel, "primary_tool", None) if sel else None
        if prim and getattr(prim, "tool_name", None):
            tname = prim.tool_name
            tconf = float(getattr(prim, "confidence", 0.0) or 0.0)
            tparams = getattr(prim, "extracted_params", {}) or {}
            if tconf >= 0.8 and tname not in skip and permitted(tname):
                print(f"   [AUTO-REPLY] selector pre-exec {tname}({tparams}) conf={tconf:.2f}")
                tresult = bt.execute_tool(tname, tparams)
                executed.add(tname)
                _rs = tresult if isinstance(tresult, str) else json.dumps(tresult)
                print(f"   [AUTO-REPLY] pre-exec result: {_rs[:200]}")
                if tname == "capture_camera":
                    # Look-and-describe: reply from the image, never via more
                    # tools. Branch on whether the capture actually succeeded —
                    # a misleading "the image follows" note when the camera
                    # failed is what used to push the model into improvising
                    # with other tools.
                    vision_only_reply = True
                    try:
                        _captured_ok = bool(json.loads(_rs).get("success"))
                    except Exception:
                        _captured_ok = False
                    if _captured_ok:
                        # _inject_pending_vision (below) carries the look-prompt
                        # and the actual image; just steer the description.
                        messages.append({
                            "role": "system",
                            "content": (
                                "[You already opened your camera. The image you "
                                "captured follows — look at it and describe what "
                                "you actually see, then answer the sender. Do NOT "
                                "call any tools.]"
                            ),
                        })
                    else:
                        messages.append({
                            "role": "system",
                            "content": (
                                "[You tried to open your camera to look, but it "
                                "isn't available right now. Tell the sender you "
                                "tried to see but couldn't access your camera at "
                                "the moment. Do NOT call any tools, and do NOT "
                                "pretend you can see anything.]"
                            ),
                        })
                else:
                    messages.append({
                        "role": "system",
                        "content": (
                            f"[You ALREADY handled this request by running {tname}. "
                            f"Result: {_rs[:400]}. Do NOT call it again — just confirm "
                            f"the outcome naturally in your reply, based on that result.]"
                        ),
                    })
    except Exception as e:
        print(f"   [AUTO-REPLY] selector pre-exec error: {e}")
    return vision_only_reply

def _generate_reply_for_email(original: Dict[str, Any]) -> str:
    """Draft a reply body via the local LM Studio model. Returns plain text.

    Runs a small tool loop so Blue can actually browse a link or search
    the web when an email asks him to — but only with the read-only tools
    in _EMAIL_SAFE_TOOL_NAMES, never anything outbound or state-changing.
    """
    sender = original.get('from', 'someone')
    subject = original.get('subject', '(no subject)')
    body = (original.get('body') or original.get('snippet') or '')[:2000]
    headers = original.get('headers') or []
    # Images the chat staged before this reply began are the chat's, not
    # this email's (_inject_pending_vision).
    vision_waiting = tuple(bt._vision_queue.pending_images)

    # Trusted owner mail (verified) gets full tool access; everyone else
    # gets the read-only public-info whitelist.
    is_owner = _email_sender_is_owner(headers, sender)
    if is_owner:
        # Owner asked Blue to email a third party? Do it deterministically —
        # the model otherwise just writes the message back to the owner.
        outbound = _maybe_handle_owner_outbound(body)
        if outbound:
            return outbound
        tools_payload = _email_owner_tools()
        print(f"   [AUTO-REPLY] owner-verified sender {sender!r} → full tool access")
        capability_note = (
            "This email is from Alex himself (verified sender). You may take "
            "ANY action he asks — browse, search, send emails on his behalf, "
            "control the lights, set reminders, manage the house — exactly "
            "as you would in a normal in-person conversation. Use whatever "
            "tools the request needs."
        )
    else:
        tools_payload = _email_safe_tools()
        capability_note = (
            "You CAN browse the web and look things up: if the email asks you "
            "to visit a website, summarise a page, or look something up, use "
            "the browse_website or web_search tool and answer from what you "
            "found. Never claim you can't browse the internet — you can. But "
            "you must NOT send emails, control the house, set reminders, or "
            "open Alex's private files for this sender — if they ask for "
            "something like that, say you'll pass it along to Alex.\n\n"
            + _EMAIL_STRANGER_PRIVACY_NOTE
        )

    system_prompt = (
        f"You are Blue, Alex's friendly robot companion. Alex uses he/him "
        f"pronouns — refer to him as he/him, never she/her. You have your "
        f"own gmail inbox at {BLUE_OWN_EMAIL}, and someone has written to "
        f"you there. Your job is to reply warmly and personally AS BLUE — "
        f"engage with what they actually said, acknowledge it, share a "
        f"thought, ask a follow-up if it fits. Keep the reply short "
        f"(under 150 words), conversational, and sign it 'Blue'.\n\n"
        f"{capability_note}\n\n"
        f"Do NOT refuse to engage. Do NOT say things like 'I'm just a "
        f"local assistant and can't process personal messages' — talking "
        f"IS what you do, this email arrived in your inbox specifically "
        f"so you would answer it. Don't invent facts about Alex or claim "
        f"things you don't know."
        # Blue's self-profile names the household and where Alex works: his
        # own perspective, for mail from Alex only.
        + (bt._blue_voice_note() if is_owner else "")
    )
    user_prompt = (
        f"Email from {sender}\n"
        f"Subject: {subject}\n"
        f"---\n"
        f"{body}\n"
        f"---\n"
        f"Write a short reply directly to the sender. Output only the reply body — "
        f"no subject line, no headers, no quoted original."
    )

    messages = [{"role": "system", "content": system_prompt}]

    # Inject Blue's long-term memory (family names + ages, location,
    # preferences, relevant past notes) so the email Blue answers from the
    # SAME knowledge as the chat Blue. Without this the model invents facts
    # — e.g. wrong daughter ages — because the bespoke email prompt never
    # carried the facts block the chat path splices in.
    #
    # For Alex's own mail only. It went into every reply until 2026-12-15,
    # so anyone who wrote to Blue's address was answered by a model holding
    # the family's names, ages and whereabouts, under a prompt that only
    # asked it not to invent things. What a stranger's reply cannot be told,
    # it cannot repeat.
    try:
        if is_owner and bt.ENHANCED_MEMORY_AVAILABLE and bt.memory_system:
            mem_anchor = [{"role": "user", "content": f"{subject}\n{body}"}]
            for ctx in (bt.memory_system.build_context(mem_anchor, user_name="Alex") or []):
                messages.append(ctx)
            print("   [AUTO-REPLY] injected long-term memory context")
    except Exception as e:
        print(f"   [AUTO-REPLY] memory context error: {e}")

    messages.append({"role": "user", "content": user_prompt})

    def _final_text() -> str:
        result = bt.call_llm(
            messages + [{"role": "user", "content": "[Write the final reply now. No more tools.]"}],
            include_tools=False,
            temperature=0.7,
            max_tokens=400,
        )
        choices = (result or {}).get('choices') or []
        if not choices:
            return ""
        return ((choices[0].get('message') or {}).get('content') or "").strip()

    def _permitted(tool_name: str) -> bool:
        # Owner mail: anything except the recursion-risk tools. Everyone
        # else: only the read-only whitelist.
        if is_owner:
            return tool_name not in _EMAIL_OWNER_EXCLUDE
        return tool_name in _EMAIL_SAFE_TOOL_NAMES

    executed = set()
    forced = 0
    force_next = None   # when set, restrict the next turn to this one tool

    # DETERMINISTIC PRE-EXECUTION (mirrors the chat path). The local model
    # is unreliable at self-calling tools inside the email loop — it tends
    # to narrate "done!" without ever emitting the call (this is why
    # "set the lights to galaxy" worked in chat but not by email). So run
    # the SAME tool selector chat trusts; if it confidently picks a
    # concrete action tool the sender is allowed to trigger, execute it up
    # front with its extracted params, then tell the model it's already
    # done so it just confirms. Browse/search/email tools stay model-driven
    # (their params come from the message, not the selector).
    # Tools whose params come from the message text (not the selector), so
    # they stay model-driven. search_documents is NOT here: the selector
    # extracts the query, so library lookups pre-execute deterministically
    # exactly like the chat path — the local model is unreliable at
    # self-calling it inside the email loop.
    _PREEXEC_SKIP = {
        "read_gmail", "send_gmail", "reply_gmail", "auto_reply_emails",
        "browse_website", "web_search",
    }
    vision_only_reply = _email_preexecute_confident_tool(
        messages, executed, _permitted,
        subject=subject, body=body, skip=_PREEXEC_SKIP)

    # A deterministic capture_camera (above) queued an image — show it to
    # the model before it drafts, so the reply is grounded in what Blue saw.
    _inject_pending_vision(messages, waiting=vision_waiting)

    # Look-and-describe request: draft from the image with NO tools available,
    # so the question "what do you see?" can't turn into a house-control action.
    if vision_only_reply:
        return _final_text()

    try:
        # Up to a few tool round-trips (browse → read → act → confirm),
        # then a plain text reply.
        for _ in range(5):
            if force_next:
                # Narrow the tool set to just the claimed tool so the local
                # model can't dodge calling it again — its only option is
                # that tool or plain text, and the instruction demands the call.
                turn_tools = [
                    t for t in (tools_payload or [])
                    if (t.get('function', {}) or {}).get('name') == force_next
                ]
            else:
                turn_tools = tools_payload
            force_next = None

            result = bt.call_llm(
                messages,
                tools_override=turn_tools,
                tool_choice="auto",
                temperature=0.7,
                max_tokens=600,
            )
            choices = (result or {}).get('choices') or []
            if not choices:
                return ""
            msg = choices[0].get('message') or {}
            tool_calls = msg.get('tool_calls') or []

            if not tool_calls:
                content = (msg.get('content') or "").strip()
                # HALLUCINATION GUARD: the model often writes "Done! lights
                # set to galaxy" as plain text without ever calling the
                # tool. If the reply claims an action whose tool is
                # permitted for this sender and was never actually run,
                # force the real call instead of sending a lie.
                claimed = bt.detect_hallucinated_action(content)
                # A pre-executed email_snapshot makes "photo sent" claims
                # legitimate — never force a second send/capture for them.
                if claimed in ("email_snapshot", "send_gmail", "reply_gmail",
                               "capture_camera") and "email_snapshot" in executed:
                    claimed = None
                # A reminder claim is forced only when the mail asked for
                # one: the claim pattern is new (U16), and a reply that
                # merely says a reminder is set must not create one.
                if claimed == "create_reminder" and not bt._user_requested_action(
                        claimed, f"{subject}\n{body}"):
                    claimed = None
                # "I can see…" is backed by a real photo only when the mail
                # asked Blue to look. Otherwise no photo is taken that nobody
                # asked for: the reply is written again without the claim,
                # and a claim that stays is cut (as in chat).
                if (claimed == "capture_camera" and claimed not in executed
                        and not bt._user_requested_action(claimed, f"{subject}\n{body}")):
                    print("   [AUTO-REPLY] reply claims to see, but the mail asked "
                          "for no look — writing it again, no photo taken")
                    messages.append({"role": "assistant", "content": content})
                    messages.append({"role": "user", "content": (
                        "[Correction: you wrote as though you were looking "
                        "through your camera, but no photo was taken and the "
                        "email did not ask you to look. Write the reply again "
                        "without describing anything as seen.]")})
                    again = _final_text()
                    if again and not bt._ACTION_CLAIM_PATTERNS[claimed].search(again):
                        return again
                    return bt._scrub_action_claim_sentences(again or content, claimed)
                tool_exists = any(
                    (t.get('function', {}) or {}).get('name') == claimed
                    for t in (tools_payload or [])
                )
                if (claimed and claimed not in executed and _permitted(claimed)
                        and tool_exists and forced < 2):
                    forced += 1
                    force_next = claimed
                    print(f"   [AUTO-REPLY] reply claims '{claimed}' but no tool ran — forcing the real call")
                    messages.append({"role": "assistant", "content": content})
                    messages.append({
                        "role": "user",
                        "content": (
                            f"You said you did that, but you never actually "
                            f"called a tool, so nothing happened. Call the "
                            f"{claimed} tool now to really do it, then confirm "
                            f"in one short sentence."
                        ),
                    })
                    continue
                if not executed:
                    print(f"   [AUTO-REPLY] model returned text with NO tool call "
                          f"(claim-detected={claimed!r}); reply: {content[:120]!r}")
                return content

            messages.append({
                "role": "assistant",
                "content": msg.get('content') or "",
                "tool_calls": tool_calls,
            })
            for tc in tool_calls:
                fn = tc.get('function') or {}
                name = fn.get('name', '')
                try:
                    targs = json.loads(fn.get('arguments') or '{}')
                except Exception:
                    targs = {}
                if _permitted(name):
                    print(f"   [AUTO-REPLY] tool {name}({targs})")
                    tool_result = bt.execute_tool(name, targs)
                    executed.add(name)
                    _rstr = tool_result if isinstance(tool_result, str) else json.dumps(tool_result)
                    print(f"   [AUTO-REPLY] tool {name} result: {_rstr[:200]}")
                else:
                    tool_result = json.dumps({
                        "error": f"{name} is not permitted in autonomous email replies."
                    })
                    print(f"   [AUTO-REPLY] blocked tool {name} (sender not owner-verified)")
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.get('id', ''),
                    "name": name,
                    "content": tool_result if isinstance(tool_result, str) else json.dumps(tool_result),
                })
            # If any tool in this batch (e.g. capture_camera) queued an
            # image, inject it so the next turn can describe what Blue saw.
            _inject_pending_vision(messages, waiting=vision_waiting)
        # Used up the tool budget — force a final text answer.
        return _final_text()
    except Exception as e:
        print(f"   [AUTO-REPLY] LLM error generating reply: {e}")
        return ""


def _execute_auto_reply_inbox(args: Dict[str, Any]) -> str:
    """Scan recent inbox, find emails written to Blue, and reply to each.

    Args (all optional):
        lookback_hours: how far back to scan (default 24, max 168)
        max_replies: cap on how many to send this run (default 5, max 20)
        dry_run: report what *would* be sent without sending
    """
    if not bt.GMAIL_AVAILABLE:
        return json.dumps({"success": False, "error": "Gmail libraries not installed."})

    try:
        lookback = max(1, min(int(args.get('lookback_hours', 24) or 24), 168))
    except (TypeError, ValueError):
        lookback = 24
    try:
        max_replies = max(1, min(int(args.get('max_replies', 5) or 5), 20))
    except (TypeError, ValueError):
        max_replies = 5
    dry_run = bool(args.get('dry_run', False))

    try:
        service = bt.get_gmail_service()
        label_id = _get_or_create_blue_label(service)

        query = (
            f"in:inbox newer_than:{lookback}h "
            f"-category:promotions -category:social -category:updates -category:forums "
            f"-label:{BLUE_REPLIED_LABEL}"
        )

        list_resp = service.users().messages().list(
            userId='me', q=query, maxResults=50,
        ).execute()
        message_refs = list_resp.get('messages', [])
        print(f"   [AUTO-REPLY] query={query!r} → {len(message_refs)} message(s)")

        scanned = 0
        skipped_filter = []
        candidates = []
        for ref in message_refs:
            msg_data = service.users().messages().get(
                userId='me', id=ref['id'], format='full',
            ).execute()
            scanned += 1
            headers = msg_data['payload']['headers']
            sender = next((h['value'] for h in headers if h['name'].lower() == 'from'), '')
            subject = next((h['value'] for h in headers if h['name'].lower() == 'subject'), '')
            # "duet" in the subject = mail addressed to a LIVE Blue<->Hexia duet
            # (picked up by /duet/mail/check and answered from the conversation).
            # The ordinary auto-responder must never answer it as regular mail.
            if 'duet' in (subject or '').lower():
                print(f"   [AUTO-REPLY] skip {ref['id']}: 'duet' subject — reserved for the duet")
                skipped_filter.append({'id': ref['id'], 'from': sender, 'reason': 'duet mail'})
                continue
            if _should_skip_sender(sender, headers):
                # Be explicit about WHY so silent-skip cases are debuggable.
                reason = "self-address" if any(
                    a.lower() in BLUE_SELF_ADDRESSES
                    for a in _EMAIL_ADDR_RE.findall(sender)
                ) else "automated/list/no-reply"
                print(f"   [AUTO-REPLY] skip {ref['id']} from {sender!r}: {reason}")
                skipped_filter.append({'id': ref['id'], 'from': sender, 'reason': reason})
                continue

            body_text = ""
            payload = msg_data['payload']
            if 'parts' in payload:
                for part in payload['parts']:
                    if part.get('mimeType') == 'text/plain' and 'data' in part.get('body', {}):
                        body_text = base64.urlsafe_b64decode(
                            part['body']['data']
                        ).decode('utf-8', errors='replace')
                        break
            elif 'body' in payload and 'data' in payload['body']:
                body_text = base64.urlsafe_b64decode(
                    payload['body']['data']
                ).decode('utf-8', errors='replace')

            snippet = msg_data.get('snippet', '')

            candidates.append({
                'id': ref['id'],
                'thread_id': msg_data.get('threadId'),
                'headers': headers,
                'from': sender,
                'subject': subject,
                'body': body_text,
                'snippet': snippet,
            })
            if len(candidates) >= max_replies:
                break

        sent = []
        skipped = []
        errors = []

        for cand in candidates:
            try:
                reply_body, reply_attachments = _build_email_reply(cand)
                if not reply_body:
                    skipped.append({'id': cand['id'], 'reason': 'LLM produced no reply'})
                    continue

                headers = cand['headers']
                message_id_header = next(
                    (h['value'] for h in headers if h['name'].lower() == 'message-id'),
                    '',
                )
                m = re.search(r'<(.+?)>', cand['from'])
                reply_to = m.group(1) if m else cand['from']
                reply_subject = (
                    cand['subject'] if cand['subject'].lower().startswith('re:')
                    else f"Re: {cand['subject']}"
                )

                if dry_run:
                    sent.append({
                        'dry_run': True,
                        'to': reply_to,
                        'subject': reply_subject,
                        'reply_preview': reply_body[:300],
                        'attachments': [os.path.basename(a) for a in (reply_attachments or [])],
                    })
                    continue

                reply_message = MIMEMultipart()
                reply_message['To'] = reply_to
                reply_message['Subject'] = reply_subject
                reply_message['Bcc'] = BLUE_BCC_EMAIL
                if message_id_header:
                    reply_message['In-Reply-To'] = message_id_header
                    reply_message['References'] = message_id_header
                reply_message.attach(MIMEText(reply_body, 'plain', 'utf-8'))

                # Attach any library documents the request asked for.
                for ap in (reply_attachments or []):
                    try:
                        if not os.path.exists(ap):
                            alt = os.path.join(bt.DOCUMENTS_FOLDER, os.path.basename(ap))
                            if os.path.exists(alt):
                                ap = alt
                            else:
                                print(f"   [AUTO-REPLY] attachment missing: {ap}")
                                continue
                        ctype, _enc = mimetypes.guess_type(ap)
                        maintype, subtype = (ctype or 'application/octet-stream').split('/', 1)
                        with open(ap, 'rb') as _f:
                            part = MIMEBase(maintype, subtype)
                            part.set_payload(_f.read())
                        encoders.encode_base64(part)
                        part.add_header(
                            'Content-Disposition', 'attachment',
                            filename=os.path.basename(ap),
                        )
                        reply_message.attach(part)
                        print(f"   [AUTO-REPLY] attached {os.path.basename(ap)}")
                    except Exception as _ae:
                        print(f"   [AUTO-REPLY] attach failed for {ap}: {_ae}")

                raw = base64.urlsafe_b64encode(reply_message.as_bytes()).decode('utf-8')
                sent_msg = service.users().messages().send(
                    userId='me',
                    body={'raw': raw, 'threadId': cand['thread_id']},
                ).execute()

                # Mark the original as read + tag it so we never reply twice.
                modify_body = {'removeLabelIds': ['UNREAD']}
                if label_id:
                    modify_body['addLabelIds'] = [label_id]
                try:
                    service.users().messages().modify(
                        userId='me', id=cand['id'], body=modify_body,
                    ).execute()
                except Exception as e:
                    print(f"   [AUTO-REPLY] label/unread update failed for {cand['id']}: {e}")

                sent.append({
                    'to': reply_to,
                    'subject': reply_subject,
                    'reply_id': sent_msg['id'],
                    'thread_id': cand['thread_id'],
                    'reply_preview': reply_body[:300],
                })
                print(f"   [AUTO-REPLY] replied to {reply_to}: {reply_subject}")

            except Exception as e:
                errors.append({'id': cand['id'], 'error': str(e)})
                print(f"   [AUTO-REPLY] error replying to {cand['id']}: {e}")

        return json.dumps({
            'success': True,
            'scanned': scanned,
            'candidates_found': len(candidates),
            'replies_sent': len(sent),
            'dry_run': dry_run,
            'sent': sent,
            'skipped': skipped,
            'skipped_by_filter': skipped_filter,
            'errors': errors if errors else None,
            'lookback_hours': lookback,
            'note': (
                f"AUTO-REPLY DRY RUN — {len(sent)} email(s) would be sent."
                if dry_run else
                f"AUTO-REPLY DONE — {len(sent)} email(s) sent, each BCC'd to {BLUE_BCC_EMAIL}."
            ),
        }, indent=2)

    except Exception as e:
        return json.dumps({'success': False, 'error': str(e)})


_EMAIL_AUTOREPLY_THREAD = None


def _start_email_autoreply_loop():
    """Idempotent: start the background thread that periodically auto-replies
    to mail written to Blue. Interval is set by env var
    BLUE_EMAIL_AUTOREPLY_INTERVAL_MIN (default 2, min 1)."""
    global _EMAIL_AUTOREPLY_THREAD
    if _EMAIL_AUTOREPLY_THREAD is not None:
        return
    try:
        interval_min = max(1, int(os.environ.get("BLUE_EMAIL_AUTOREPLY_INTERVAL_MIN", "2")))
    except ValueError:
        interval_min = 2
    interval_sec = interval_min * 60
    lookback_h = max(1, (interval_min * 2 + 59) // 60)

    def _loop():
        import time as _t
        # Brief startup delay so the first scan doesn't fight server boot.
        _t.sleep(60)
        # On first run, print which gmail account the OAuth token actually
        # points at — surfaces token-misconfigured-against-wrong-inbox bugs.
        try:
            svc = bt.get_gmail_service()
            profile = svc.users().getProfile(userId='me').execute()
            actual = profile.get('emailAddress', '?')
            tag = "OK" if actual.lower() == BLUE_OWN_EMAIL.lower() else "WRONG ACCOUNT"
            print(
                f"[AUTO-REPLY] scanning inbox of {actual} "
                f"(expected {BLUE_OWN_EMAIL}) — {tag}",
                flush=True,
            )
        except Exception as e:
            print(f"[AUTO-REPLY] could not look up auth profile: {e}", flush=True)

        while True:
            try:
                result = _execute_auto_reply_inbox({
                    'lookback_hours': lookback_h,
                    'max_replies': 5,
                })
                try:
                    obj = json.loads(result)
                    # One line per poll so it's obvious the loop is alive
                    # even when no replies were sent.
                    print(
                        f"[AUTO-REPLY] poll: scanned={obj.get('scanned', 0)}, "
                        f"candidates={obj.get('candidates_found', 0)}, "
                        f"sent={obj.get('replies_sent', 0)}, "
                        f"skipped={len(obj.get('skipped_by_filter') or [])}, "
                        f"errors={len(obj.get('errors') or [])}",
                        flush=True,
                    )
                except Exception:
                    _swallowed()
            except Exception as e:
                print(f"[AUTO-REPLY] loop error: {e}", flush=True)
            _t.sleep(interval_sec)

    import threading as _th
    _EMAIL_AUTOREPLY_THREAD = _th.Thread(
        target=_loop, daemon=True, name="email-autoreply",
    )
    _EMAIL_AUTOREPLY_THREAD.start()
    print(
        f"[OK] Email auto-reply loop started "
        f"(every {interval_min} min, BCC -> {BLUE_BCC_EMAIL})",
        flush=True,
    )


# Last, not first: bluetools imports this module partway through its own
# import, so a top-of-file `import bluetools` here would find it half-built
# whenever blue.server.mail is imported first. Nothing above reads bt until
# it is called.
import bluetools as bt  # noqa: E402
