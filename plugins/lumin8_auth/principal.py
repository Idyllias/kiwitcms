"""
Parse the identity that Azure Container Apps built-in authentication (Easy Auth)
forwards in ``X-MS-CLIENT-PRINCIPAL*`` headers (research R1).

Only call this on web paths and only while the probe says platform sign-in is on.
"""

import base64
import binascii
import json
import uuid
from dataclasses import dataclass

OID_CLAIM = "http://schemas.microsoft.com/identity/claims/objectidentifier"
TENANT_CLAIM = "http://schemas.microsoft.com/identity/claims/tenantid"
# real mailbox claims first; the UPN (preferred_username) is only a fallback
EMAIL_CLAIMS = (
    "email",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
    "preferred_username",
)

HEADER = "HTTP_X_MS_CLIENT_PRINCIPAL"
HEADER_IDP = "HTTP_X_MS_CLIENT_PRINCIPAL_IDP"
HEADER_ID = "HTTP_X_MS_CLIENT_PRINCIPAL_ID"


@dataclass(frozen=True)
class Principal:
    tenant_id: str
    object_id: str
    name: str
    email: str


class BadPrincipal(Exception):
    """The principal headers are missing or not trustworthy. ``reason`` is a code."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _guid(value):
    try:
        return str(uuid.UUID(str(value))).lower()
    except (TypeError, ValueError, AttributeError):
        return None


def _decode(blob):
    try:
        padded = blob.strip() + "=" * (-len(blob.strip()) % 4)
        data = json.loads(base64.b64decode(padded, validate=False).decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise BadPrincipal("malformed") from None
    if not isinstance(data, dict) or not isinstance(data.get("claims"), list):
        raise BadPrincipal("malformed")
    claims = {}
    for claim in data["claims"]:
        if not isinstance(claim, dict):
            raise BadPrincipal("malformed")
        typ, val = claim.get("typ"), claim.get("val")
        if isinstance(typ, str) and isinstance(val, str) and typ not in claims:
            claims[typ] = val
    return claims


def parse(meta):
    blob = meta.get(HEADER)
    if not blob:
        raise BadPrincipal("missing")

    claims = _decode(blob)

    if (meta.get(HEADER_IDP) or "").strip().lower() != "aad":
        raise BadPrincipal("wrong_idp")

    object_id = _guid(claims.get(OID_CLAIM))
    if object_id is None:
        raise BadPrincipal("no_oid")

    if _guid(meta.get(HEADER_ID)) != object_id:
        raise BadPrincipal("id_mismatch")

    tenant_id = _guid(claims.get(TENANT_CLAIM))
    if tenant_id is None:
        raise BadPrincipal("malformed")

    email = ""
    for claim in EMAIL_CLAIMS:
        value = (claims.get(claim) or "").strip().lower()
        # guest UPNs look like name_domain#EXT#@tenant and are not mailboxes
        if "@" in value and "#ext#" not in value:
            email = value
            break

    return Principal(
        tenant_id=tenant_id,
        object_id=object_id,
        name=(claims.get("name") or "").strip(),
        email=email,
    )
