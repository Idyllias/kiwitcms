# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
import importlib
import os
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from lumin8_auth import conf, menu

GUID = "11111111-1111-1111-1111-111111111111"
ENTRA = {
    "LUMIN8_AUTH_MODE": "entra",
    "LUMIN8_ENTRA_TENANT_ID": GUID,
    "LUMIN8_AUTH_PUBLIC_URL": "https://kiwi.test",
}


def base_scope(**extra):
    return {
        "DEBUG": True,
        "AUTHENTICATION_BACKENDS": [
            "django.contrib.auth.backends.ModelBackend",
            "guardian.backends.ObjectPermissionBackend",
        ],
        "MIDDLEWARE": [
            "django.contrib.sessions.middleware.SessionMiddleware",
            "django.contrib.auth.middleware.AuthenticationMiddleware",
            "django.contrib.messages.middleware.MessageMiddleware",
        ],
        "REGISTRATION_ENABLED": True,
        **extra,
    }


class RefusalTests(SimpleTestCase):
    def refused(self, environ, fragment, debug=True):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            conf.load(environ, debug)
        self.assertIn(fragment, str(ctx.exception))
        for key, value in environ.items():
            if len(value) > 6 and key != "LUMIN8_AUTH_API_PATHS":
                self.assertNotIn(value, str(ctx.exception))

    def test_bad_mode(self):
        self.refused({"LUMIN8_AUTH_MODE": "bogus"}, "LUMIN8_AUTH_MODE must be one of")

    def test_dev_in_production_build(self):
        env = {
            "LUMIN8_AUTH_MODE": "dev",
            "LUMIN8_DEV_USER_EMAIL": "d@x.test",
            "LUMIN8_PRODUCTION_BUILD": "1",
        }
        self.refused(env, "not allowed in a production build")

    def test_dev_with_debug_off(self):
        env = {"LUMIN8_AUTH_MODE": "dev", "LUMIN8_DEV_USER_EMAIL": "d@x.test"}
        self.refused(env, "not allowed in a production build", debug=False)

    def test_dev_allowed_with_debug(self):
        env = {"LUMIN8_AUTH_MODE": "dev", "LUMIN8_DEV_USER_EMAIL": "d@x.test"}
        self.assertEqual(conf.load(env, True).mode, "dev")

    def test_entra_requires_tenant_and_url(self):
        self.refused(
            {"LUMIN8_AUTH_MODE": "entra", "LUMIN8_AUTH_PUBLIC_URL": "https://k.test"},
            "LUMIN8_ENTRA_TENANT_ID is required",
        )
        self.refused(
            {"LUMIN8_AUTH_MODE": "entra", "LUMIN8_ENTRA_TENANT_ID": GUID},
            "LUMIN8_AUTH_PUBLIC_URL is required",
        )

    def test_url_rules(self):
        for bad in (
            "http://kiwi.test",
            "https://kiwi.test/path",
            "https://kiwi.test/?a=1",
            "kiwi.test",
        ):
            self.refused(
                {**ENTRA, "LUMIN8_AUTH_PUBLIC_URL": bad},
                "LUMIN8_AUTH_PUBLIC_URL must be an https:// origin without a path",
            )
        cfg = conf.load({**ENTRA, "LUMIN8_AUTH_PUBLIC_URL": "https://kiwi.test/"}, True)
        self.assertEqual(cfg.public_url, "https://kiwi.test")

    def test_guids(self):
        self.refused(
            {**ENTRA, "LUMIN8_ENTRA_TENANT_ID": "nope"},
            "LUMIN8_ENTRA_TENANT_ID must be a GUID",
        )
        self.refused(
            {**ENTRA, "LUMIN8_BOOTSTRAP_ADMIN_OID": "nope"},
            "LUMIN8_BOOTSTRAP_ADMIN_OID must be a GUID",
        )

    def test_dev_needs_email(self):
        self.refused({"LUMIN8_AUTH_MODE": "dev"}, "LUMIN8_DEV_USER_EMAIL is required")

    def test_hops(self):
        for bad in ("-1", "6", "x"):
            self.refused(
                {**ENTRA, "LUMIN8_AUTH_TRUSTED_PROXY_HOPS": bad},
                "LUMIN8_AUTH_TRUSTED_PROXY_HOPS must be an integer 0-5",
            )
        self.assertEqual(
            conf.load(
                {**ENTRA, "LUMIN8_AUTH_TRUSTED_PROXY_HOPS": "0"}, True
            ).proxy_hops,
            0,
        )

    def test_api_paths(self):
        for bad in (
            "/",
            "json-rpc/",
            "/json-rpc",
            "/accounts/x/",
            "/admin/",
            "/lumin8_auth/api/",
            "/a/,",
        ):
            self.refused(
                {**ENTRA, "LUMIN8_AUTH_API_PATHS": bad},
                "LUMIN8_AUTH_API_PATHS entries must",
            )
        cfg = conf.load({**ENTRA, "LUMIN8_AUTH_API_PATHS": "/a/, /b/"}, True)
        self.assertEqual(cfg.api_paths, ("/a/", "/b/"))


class ApplyTests(SimpleTestCase):
    def test_off_changes_nothing(self):
        scope = base_scope()
        before = {k: list(v) if isinstance(v, list) else v for k, v in scope.items()}
        conf.apply(scope, {})
        self.assertEqual(scope["LUMIN8_AUTH"].mode, "off")
        for key, value in before.items():
            self.assertEqual(scope[key], value)

    def test_entra_swaps_backend_only(self):
        scope = base_scope()
        conf.apply(scope, ENTRA)
        self.assertEqual(
            scope["AUTHENTICATION_BACKENDS"],
            [
                "lumin8_auth.backends.EntraBackend",
                "lumin8_auth.backends.ServiceAccountBackend",
                "guardian.backends.ObjectPermissionBackend",
            ],
        )
        self.assertFalse(scope["REGISTRATION_ENABLED"])

    def test_middleware_position(self):
        scope = base_scope()
        conf.apply(scope, ENTRA)
        mw = scope["MIDDLEWARE"]
        i = mw.index("django.contrib.auth.middleware.AuthenticationMiddleware")
        self.assertEqual(mw[i + 1], "lumin8_auth.middleware.IdentityMiddleware")

    def test_idempotent(self):
        scope = base_scope()
        conf.apply(scope, ENTRA)
        first = (list(scope["AUTHENTICATION_BACKENDS"]), list(scope["MIDDLEWARE"]))
        conf.apply(scope, ENTRA)
        self.assertEqual((scope["AUTHENTICATION_BACKENDS"], scope["MIDDLEWARE"]), first)

    def test_missing_model_backend(self):
        scope = base_scope(
            AUTHENTICATION_BACKENDS=["guardian.backends.ObjectPermissionBackend"]
        )
        with self.assertRaises(ImproperlyConfigured):
            conf.apply(scope, ENTRA)

    def test_does_not_mutate_original_lists(self):
        backends = ["django.contrib.auth.backends.ModelBackend"]
        scope = base_scope(AUTHENTICATION_BACKENDS=backends)
        conf.apply(scope, ENTRA)
        self.assertEqual(backends, ["django.contrib.auth.backends.ModelBackend"])


class MenuTests(SimpleTestCase):
    def reload(self, mode):

        with mock.patch.dict(os.environ, {"LUMIN8_AUTH_MODE": mode}):
            return importlib.reload(menu).MENU_ITEMS

    def test_menu(self):
        try:
            self.assertEqual(self.reload("off"), [])
            self.assertEqual(len(self.reload("entra")), 1)
        finally:
            self.reload("entra")
