# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
from django.test import Client, TestCase
from django.urls import NoReverseMatch, reverse

from lumin8_auth.tests.fakes import AuthTestMixin, principal_headers


class PasswordPageTests(AuthTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.user = self.make_user("ann")
        self.oid = self.make_link(self.user)
        self.headers = principal_headers(self.oid)

    def test_login_redirects_to_safe_next(self):
        r = self.client.get("/accounts/login/?next=/plan/search/", **self.headers)
        self.assertRedirects(r, "/plan/search/", fetch_redirect_response=False)
        r = self.client.get("/accounts/login/?next=https://evil.test/", **self.headers)
        self.assertRedirects(r, "/", fetch_redirect_response=False)
        r = self.client.get("/accounts/login/?next=//evil.test/", **self.headers)
        self.assertRedirects(r, "/", fetch_redirect_response=False)

    def test_other_password_pages_redirect_home(self):
        for path in (
            "/accounts/register/",
            "/accounts/passwordreset/",
            "/accounts/passwordreset/done/",
            "/admin/login/",
            "/admin/password_change/",
        ):
            r = self.client.get(path, **self.headers)
            self.assertRedirects(r, "/", fetch_redirect_response=False, msg_prefix=path)

    def test_registration_not_mounted(self):
        with self.assertRaises(NoReverseMatch):
            reverse("tcms-register")

    def test_logout_post_ends_session_and_redirects_to_platform(self):
        self.client.get("/", **self.headers)
        self.assertIn("_auth_user_id", self.client.session)
        r = self.client.post("/accounts/logout/", **self.headers)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(
            r["Location"],
            "/.auth/logout?post_logout_redirect_uri=/lumin8_auth/signed-out/",
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_logout_requires_csrf_and_post(self):
        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(
            strict.post("/accounts/logout/", **self.headers).status_code, 403
        )
        self.assertEqual(
            self.client.get("/accounts/logout/", **self.headers).status_code, 405
        )

    def test_signed_out_is_anonymous_even_with_forged_headers(self):
        r = self.client.get("/lumin8_auth/signed-out/", **self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertFalse(r.wsgi_request.user.is_authenticated)
