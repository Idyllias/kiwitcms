# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
import base64
import json

from django.test import SimpleTestCase

from lumin8_auth import principal
from lumin8_auth.tests.fakes import principal_headers

OID = "22222222-2222-2222-2222-222222222222"


def headers_with(claims, idp="aad", id_=OID):
    blob = base64.b64encode(json.dumps({"claims": claims}).encode()).decode()
    return {
        "HTTP_X_MS_CLIENT_PRINCIPAL": blob,
        "HTTP_X_MS_CLIENT_PRINCIPAL_IDP": idp,
        "HTTP_X_MS_CLIENT_PRINCIPAL_ID": id_,
    }


OID_T = "http://schemas.microsoft.com/identity/claims/objectidentifier"
TID_T = "http://schemas.microsoft.com/identity/claims/tenantid"
TID = "11111111-1111-1111-1111-111111111111"


class ParseTests(SimpleTestCase):
    def reason(self, meta):
        with self.assertRaises(principal.BadPrincipal) as ctx:
            principal.parse(meta)
        for value in meta.values():
            if len(value) > 20:
                self.assertNotIn(value, str(ctx.exception))
        return ctx.exception.reason

    def test_valid(self):
        p = principal.parse(
            principal_headers(OID.upper(), name="Ann Lee", email="Ann@X.Test")
        )
        self.assertEqual(
            (p.object_id, p.tenant_id, p.name, p.email),
            (OID, TID, "Ann Lee", "ann@x.test"),
        )

    def test_missing(self):
        self.assertEqual(self.reason({}), "missing")

    def test_malformed(self):
        self.assertEqual(
            self.reason({"HTTP_X_MS_CLIENT_PRINCIPAL": "!!!notbase64"}), "malformed"
        )
        blob = base64.b64encode(b"not json").decode()
        self.assertEqual(self.reason({"HTTP_X_MS_CLIENT_PRINCIPAL": blob}), "malformed")

    def test_wrong_idp(self):
        self.assertEqual(self.reason(principal_headers(OID, idp="google")), "wrong_idp")

    def test_id_mismatch(self):
        other = "33333333-3333-3333-3333-333333333333"
        self.assertEqual(self.reason(principal_headers(OID, id_=other)), "id_mismatch")

    def test_no_oid(self):
        self.assertEqual(
            self.reason(headers_with([{"typ": TID_T, "val": TID}])), "no_oid"
        )

    def test_email_fallback_order(self):
        base = [{"typ": OID_T, "val": OID}, {"typ": TID_T, "val": TID}]
        em = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress"
        p = principal.parse(
            headers_with(
                base
                + [{"typ": em, "val": "c@x.test"}, {"typ": "email", "val": "b@x.test"}]
            )
        )
        self.assertEqual(p.email, "b@x.test")
        p = principal.parse(headers_with(base + [{"typ": em, "val": "c@x.test"}]))
        self.assertEqual(p.email, "c@x.test")
        p = principal.parse(
            headers_with(
                base
                + [
                    {"typ": "preferred_username", "val": "a@x.test"},
                    {"typ": "email", "val": "b@x.test"},
                ]
            )
        )
        self.assertEqual(p.email, "b@x.test")  # the mail claim beats the UPN
        p = principal.parse(
            headers_with(base + [{"typ": "preferred_username", "val": "a@x.test"}])
        )
        self.assertEqual(p.email, "a@x.test")  # the UPN is only a fallback

    def test_guest_upn_is_not_a_mailbox(self):
        base = [{"typ": OID_T, "val": OID}, {"typ": TID_T, "val": TID}]
        upn = "ann_other.test#EXT#@tenant.onmicrosoft.com"
        p = principal.parse(
            headers_with(base + [{"typ": "preferred_username", "val": upn}])
        )
        self.assertEqual(p.email, "")
        p = principal.parse(
            headers_with(
                base
                + [
                    {"typ": "preferred_username", "val": upn},
                    {"typ": "email", "val": "ann@other.test"},
                ]
            )
        )
        self.assertEqual(p.email, "ann@other.test")

    def test_padding_tolerant(self):
        meta = principal_headers(OID)
        meta["HTTP_X_MS_CLIENT_PRINCIPAL"] = meta["HTTP_X_MS_CLIENT_PRINCIPAL"].rstrip(
            "="
        )
        self.assertEqual(principal.parse(meta).object_id, OID)
