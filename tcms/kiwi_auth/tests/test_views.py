# -*- coding: utf-8 -*-
# pylint: disable=invalid-name

import datetime
from http import HTTPStatus

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sites.models import Site
from django.template import loader
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from mock import patch

from tcms import signals
from tcms.kiwi_auth import forms
from tcms.kiwi_auth.models import UserActivationKey
from tcms.tests import deny_certain_email_addresses, user_should_have_perm
from tcms.tests.factories import UserFactory

from . import __FOR_TESTING__

User = get_user_model()  # pylint: disable=invalid-name


class TestSetRandomKey(TestCase):
    """Test case for UserActivationKey.set_random_key_for_user"""

    @classmethod
    def setUpTestData(cls):
        cls.new_user = UserFactory()

    @patch("tcms.kiwi_auth.models.datetime")
    def test_set_random_key(self, mock_datetime):
        now = timezone.now()
        in_7_days = datetime.timedelta(7)

        mock_datetime.datetime.today.return_value = now
        mock_datetime.timedelta.return_value = in_7_days

        activation_key = UserActivationKey.set_random_key_for_user(self.new_user)
        self.assertEqual(self.new_user, activation_key.user)
        self.assertNotEqual("", activation_key.activation_key)
        self.assertEqual(now + in_7_days, activation_key.key_expires)


class TestForceToSetRandomKey(TestCase):
    """Test case for UserActivationKey.set_random_key_for_user forcely"""

    @classmethod
    def setUpTestData(cls):
        cls.new_user = UserFactory()
        cls.origin_activation_key = UserActivationKey.set_random_key_for_user(
            cls.new_user
        )

    def test_set_random_key_forcely(self):
        new_activation_key = UserActivationKey.set_random_key_for_user(
            self.new_user, force=True
        )
        self.assertEqual(self.origin_activation_key.user, new_activation_key.user)
        self.assertNotEqual(
            self.origin_activation_key.activation_key, new_activation_key.activation_key
        )


# ### Test cases for view methods ###


class TestLogout(TestCase):
    """Test for logout view method"""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()

        cls.tester = UserFactory()
        cls.tester.set_password("password")
        cls.tester.save()
        cls.logout_url = reverse("tcms-logout")

    def test_logout_redirects_to_login_page(self):
        self.client.login(  # nosec:B106:hardcoded_password_funcarg
            username=self.tester.username, password="password"
        )
        response = self.client.post(self.logout_url, follow=True)
        self.assertRedirects(response, reverse("tcms-login"))

    def test_logout_then_goto_next(self):
        self.client.login(  # nosec:B106:hardcoded_password_funcarg
            username=self.tester.username, password="password"
        )
        next_url = reverse("tcms-login") + "?next=" + reverse("plans-search")
        response = self.client.post(self.logout_url, {"next": next_url}, follow=True)
        self.assertRedirects(response, next_url)


class TestRegistration(TestCase):
    def setUp(self):
        self.register_url = reverse("tcms-register")
        self.fake_activate_key = "secret-activate-key"

    def test_open_registration_page(self):
        response = self.client.get(self.register_url)
        _register = _("Register")
        self.assertContains(response, f">{_register}</button>")

    def assert_user_registration(self, username, follow=False):
        with patch("tcms.kiwi_auth.models.secrets") as _secrets:
            _secrets.token_hex.return_value = self.fake_activate_key

            try:
                # https://github.com/mbi/django-simple-captcha/issues/84
                # pylint: disable=import-outside-toplevel
                from captcha.conf import settings as captcha_settings

                captcha_settings.CAPTCHA_TEST_MODE = True

                response = self.client.post(
                    self.register_url,
                    {
                        "username": username,
                        "password1": __FOR_TESTING__,
                        "password2": __FOR_TESTING__,
                        "email": "new-tester@example.com",
                        "captcha_0": "PASSED",
                        "captcha_1": "PASSED",
                    },
                    follow=follow,
                )
            finally:
                captcha_settings.CAPTCHA_TEST_MODE = False

        user = User.objects.get(username=username)
        self.assertEqual("new-tester@example.com", user.email)
        self.assertFalse(user.is_active)

        key = UserActivationKey.objects.get(user=user)
        self.assertEqual(self.fake_activate_key, key.activation_key)

        return response, user

    @patch("tcms.signals.USER_REGISTERED_SIGNAL.send")
    def test_register_user_sends_signal(self, signal_mock):
        self.assert_user_registration("new-signal-tester")
        self.assertTrue(signal_mock.called)
        self.assertEqual(1, signal_mock.call_count)

    @override_settings(
        AUTO_APPROVE_NEW_USERS=True,
        ADMINS=[("Test Admin", "admin@kiwitcms.org")],
    )
    @patch("tcms.core.utils.mailto.send_mail")
    def test_signal_handler_notifies_admins(self, send_mail):
        # connect the handler b/c it is not connected by default
        signals.USER_REGISTERED_SIGNAL.connect(signals.notify_admins)

        try:
            response, user = self.assert_user_registration("signal-handler")
            self.assertRedirects(
                response, reverse("core-views-index"), target_status_code=302
            )

            # 1 - verification mail, 2 - email to admin
            self.assertTrue(send_mail.called)
            self.assertEqual(2, send_mail.call_count)

            # verify we've actually sent the admin email
            self.assertIn(
                str(_("New user awaiting approval")), send_mail.call_args_list[0][0][0]
            )
            values = {
                "username": "signal-handler",
                "user_url": f"http://testserver/admin/auth/user/{user.pk}/change/",
            }
            expected = _("""Dear Administrator,
somebody just registered an account with username %(username)s at your
Kiwi TCMS instance and is awaiting your approval!

Go to %(user_url)s to activate the account!""") % values
            self.assertEqual(
                expected.strip(), send_mail.call_args_list[0][0][1].strip()
            )
            self.assertIn("admin@kiwitcms.org", send_mail.call_args_list[0][0][-1])
        finally:
            signals.USER_REGISTERED_SIGNAL.disconnect(signals.notify_admins)

    @override_settings(AUTO_APPROVE_NEW_USERS=True)
    @patch("tcms.core.utils.mailto.send_mail")
    def test_register_user_by_email_confirmation(self, send_mail):
        response, user = self.assert_user_registration("new-tester", follow=True)
        self.assertContains(
            response,
            _(
                "Your account has been created, please check your mailbox for confirmation"
            ),
        )

        site = Site.objects.get(pk=settings.SITE_ID)
        _confirm_url = reverse("tcms-confirm", args=[self.fake_activate_key])
        confirm_url = f"http://{site.domain}{_confirm_url}"

        # Verify notification mail
        values = {
            "user": user.username,
            "confirm_url": confirm_url,
        }
        expected_subject = settings.EMAIL_SUBJECT_PREFIX + _(
            "Please confirm your Kiwi TCMS account email address"
        )
        expected_body = _("""Welcome to Kiwi TCMS!

To confirm email address for username `%(user)s` and activate your account
please follow this URL:
%(confirm_url)s

Regards,
Kiwi TCMS""") % values + "\n"
        send_mail.assert_called_once_with(
            expected_subject,
            expected_body,
            settings.DEFAULT_FROM_EMAIL,
            ["new-tester@example.com"],
            fail_silently=False,
        )

    @override_settings(
        AUTO_APPROVE_NEW_USERS=False,
        ADMINS=[("admin1", "admin1@example.com"), ("admin2", "admin2@example.com")],
    )
    def test_register_user_and_activate_by_admin(self):
        response, _user = self.assert_user_registration("plan-tester", follow=True)

        self.assertContains(
            response,
            _(
                "Your account has been created, but you need an administrator to activate it"
            ),
        )

        for name, email in settings.ADMINS:
            self.assertContains(
                response, f'<a href="mailto:{email}">{name}</a>', html=True
            )

    def test_invalid_form(self):
        response = self.client.post(
            self.register_url,
            {
                "username": "kiwi-tester",
                "password1": __FOR_TESTING__,
                "password2": f"000-{__FOR_TESTING__}",
                "email": "new-tester@example.com",
            },
            follow=False,
        )

        self.assertContains(response, _("The two password fields didn’t match."))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "registration/registration_form.html")

    def test_register_user_already_registered(self):
        User.objects.create_user("kiwi-tester", "new-tester@example.com", "password")

        response = self.client.post(
            self.register_url,
            {
                "username": "test_user",
                "password1": __FOR_TESTING__,
                "password2": __FOR_TESTING__,
                "email": "new-tester@example.com",
            },
            follow=False,
        )
        self.assertContains(response, _("A user with that email already exists."))

        user = User.objects.filter(username="test_user")
        self.assertEqual(user.count(), 0)

    @override_settings(
        EMAIL_VALIDATORS=(deny_certain_email_addresses,),
    )
    def test_custom_email_validators(self):
        response = self.client.post(
            self.register_url,
            {
                "username": "to_be_denied_user",
                "password1": __FOR_TESTING__,
                "password2": __FOR_TESTING__,
                "email": "will-be-denied@yahoo.co.in",
            },
            follow=False,
        )
        self.assertContains(response, _("@yahoo email address has been denied"))

        user = User.objects.filter(email__icontains="yahoo")
        self.assertEqual(user.count(), 0)

    def test_first_user_does_not_become_superuser(self):
        User.objects.all().delete()
        self.assertFalse(User.objects.filter(is_superuser=True).exists())
        _response, user = self.assert_user_registration("tester_1")

        self.assertFalse(user.is_active)
        self.assertFalse(user.is_superuser)
        self.assertFalse(User.objects.filter(is_superuser=True).exists())

    def test_only_one_superuser(self):
        User.objects.all().delete()
        self.assertFalse(User.objects.filter(is_superuser=True).exists())
        user1 = User.objects.create_user(
            "kiwi-tester", "tester@example.com", "password"
        )
        user1.is_superuser = True
        user1.save()

        self.assertTrue(user1.is_superuser)

        _response, user2 = self.assert_user_registration("plan-tester")
        self.assertFalse(user2.is_superuser)


class TestConfirm(TestCase):
    """Test for activation key confirmation"""

    @classmethod
    def setUpTestData(cls):
        cls.new_user = UserFactory()

    def setUp(self):
        self.new_user.is_active = False
        self.new_user.save()

    def test_fail_if_activation_key_does_not_exist(self):
        confirm_url = reverse("tcms-confirm", args=["nonexisting-activation-key"])
        response = self.client.get(confirm_url, follow=True)

        self.assertContains(
            response, _("This activation key no longer exists in the database")
        )

        # user account not activated
        user = User.objects.get(username=self.new_user.username)
        self.assertFalse(user.is_active)

    def test_fail_if_activation_key_expired(self):
        fake_activation_key = "secret-activation-key"

        with patch("tcms.kiwi_auth.models.secrets") as _secrets:
            _secrets.token_hex.return_value = fake_activation_key
            key = UserActivationKey.set_random_key_for_user(self.new_user)
            key.key_expires = timezone.now() - datetime.timedelta(days=10)
            key.save()

        confirm_url = reverse("tcms-confirm", args=[fake_activation_key])
        response = self.client.get(confirm_url, follow=True)

        self.assertContains(response, _("This activation key has expired"))

        # user account not activated
        user = User.objects.get(username=self.new_user.username)
        self.assertFalse(user.is_active)

    def test_confirm(self):
        fake_activate_key = "secret-activate-key"

        with patch("tcms.kiwi_auth.models.secrets") as _secrets:
            _secrets.token_hex.return_value = fake_activate_key
            UserActivationKey.set_random_key_for_user(self.new_user)

        confirm_url = reverse("tcms-confirm", args=[fake_activate_key])
        response = self.client.get(confirm_url, follow=True)

        self.assertContains(response, _("Your account has been activated successfully"))

        # user account activated
        user = User.objects.get(username=self.new_user.username)
        self.assertTrue(user.is_active)
        activate_key_deleted = not UserActivationKey.objects.filter(user=user).exists()
        self.assertTrue(activate_key_deleted)


class TestResetUserEmail(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = UserFactory()
        cls.other_user = UserFactory()
        cls.superuser = UserFactory(is_superuser=True)

        for user in (cls.user, cls.superuser):
            user.set_password("password")
            user.save()

    def setUp(self):
        user_should_have_perm(self.user, "auth.change_user")

    def test_user_can_reset_own_email(self):
        self.client.login(  # nosec:B106:hardcoded_password_funcarg
            username=self.user.username, password="password"
        )
        url = reverse("reset-user-email", args=[self.user.pk])

        response = self.client.get(url)
        self.assertEqual(response.status_code, HTTPStatus.OK)
        self.assertEqual(response.context["target_user"], self.user)

        response = self.client.post(
            url,
            {"email_1": "new-self@example.com", "email_2": "new-self@example.com"},
        )
        self.assertEqual(response.status_code, HTTPStatus.FOUND)
        self.assertEqual(response.url, reverse("tcms-logout"))

        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new-self@example.com")
        self.assertFalse(self.user.is_active)
        self.assertTrue(UserActivationKey.objects.filter(user=self.user).exists())

    def test_user_cannot_reset_another_users_email(self):
        self.client.login(  # nosec:B106:hardcoded_password_funcarg
            username=self.user.username, password="password"
        )
        url = reverse("reset-user-email", args=[self.other_user.pk])
        original_email = self.other_user.email

        response = self.client.get(url)
        self.assertEqual(response.status_code, HTTPStatus.FORBIDDEN)

        response = self.client.post(
            url,
            {"email_1": "attacker@example.com", "email_2": "attacker@example.com"},
        )
        self.assertEqual(response.status_code, HTTPStatus.FORBIDDEN)

        self.other_user.refresh_from_db()
        self.assertEqual(self.other_user.email, original_email)

    def test_user_cannot_reset_superuser_email(self):
        self.client.login(  # nosec:B106:hardcoded_password_funcarg
            username=self.user.username, password="password"
        )
        url = reverse("reset-user-email", args=[self.superuser.pk])
        original_email = self.superuser.email

        response = self.client.get(url)
        self.assertEqual(response.status_code, HTTPStatus.FORBIDDEN)

        response = self.client.post(
            url,
            {"email_1": "attacker@example.com", "email_2": "attacker@example.com"},
        )
        self.assertEqual(response.status_code, HTTPStatus.FORBIDDEN)

        self.superuser.refresh_from_db()
        self.assertEqual(self.superuser.email, original_email)
        self.assertTrue(self.superuser.is_active)

    def test_superuser_can_reset_another_users_email(self):
        self.client.login(  # nosec:B106:hardcoded_password_funcarg
            username=self.superuser.username, password="password"
        )
        url = reverse("reset-user-email", args=[self.other_user.pk])

        response = self.client.post(
            url,
            {"email_1": "new-other@example.com", "email_2": "new-other@example.com"},
        )
        self.assertEqual(response.status_code, HTTPStatus.FOUND)

        self.other_user.refresh_from_db()
        self.assertEqual(self.other_user.email, "new-other@example.com")
        self.assertFalse(self.other_user.is_active)
        self.assertTrue(UserActivationKey.objects.filter(user=self.other_user).exists())

    def test_unknown_user_returns_404(self):
        self.client.login(  # nosec:B106:hardcoded_password_funcarg
            username=self.user.username, password="password"
        )
        response = self.client.get(
            reverse("reset-user-email", args=[self.other_user.pk + 999])
        )
        self.assertEqual(response.status_code, HTTPStatus.NOT_FOUND)


class TestLoginViewWithCustomTemplate(TestCase):
    """Test for login view with custom template"""

    def test_get_template_names(self):
        response = self.client.get(reverse("tcms-login"))
        self.assertIsNotNone(response.template_name)
        self.assertEqual(
            response.template_name,
            ["registration/custom_login.html", "registration/login.html"],
        )


@override_settings(LANGUAGE_CODE="en")
class TestPasswordResetView(TestCase):
    """Test for password reset view"""

    def setUp(self):
        self.password_reset_url = reverse("tcms-password_reset")

    def test_form_class(self):
        response = self.client.get(self.password_reset_url)
        self.assertEqual(
            str(type(response.context["form"])),
            str(forms.PasswordResetForm),
        )

    def test_open_password_reset_page(self):
        response = self.client.get(self.password_reset_url)

        _password_reset = _("Password reset")
        self.assertContains(response, f">{_password_reset}</button>")

    @patch("tcms.kiwi_auth.forms.DjangoPasswordResetForm.send_mail")
    def test_send_mail_for_password_reset(self, send_mail):
        user = User.objects.create_user("kiwi-tester", "tester@example.com", "password")
        user.is_active = True
        user.save()

        try:
            # https://github.com/mbi/django-simple-captcha/issues/84
            # pylint: disable=import-outside-toplevel
            from captcha.conf import settings as captcha_settings

            captcha_settings.CAPTCHA_TEST_MODE = True

            response = self.client.post(
                self.password_reset_url,
                {
                    "email": "tester@example.com",
                    "captcha_0": "PASSED",
                    "captcha_1": "PASSED",
                },
                follow=True,
            )
        finally:
            captcha_settings.CAPTCHA_TEST_MODE = False

        self.assertContains(response, _("Password reset email was sent"))

        # Verify mail is sent
        send_mail.assert_called_once()

        # Verify that reset password email will contain the username as a reminder
        email_template_name = send_mail.call_args_list[0][0][1]
        context = send_mail.call_args_list[0][0][2]
        email_body = loader.render_to_string(email_template_name, context)
        self.assertIn(
            f"Your username, in case you've forgotten: {user.username}", email_body
        )

    @patch("tcms.kiwi_auth.forms.DjangoPasswordResetForm.send_mail")
    def test_password_reset_e2e(self, send_mail):
        user = User.objects.create_user("kiwi-tester", "tester@example.com", "password")
        user.is_active = True
        user.save()

        try:
            # https://github.com/mbi/django-simple-captcha/issues/84
            # pylint: disable=import-outside-toplevel
            from captcha.conf import settings as captcha_settings

            captcha_settings.CAPTCHA_TEST_MODE = True

            response = self.client.post(
                self.password_reset_url,
                {
                    "email": "tester@example.com",
                    "captcha_0": "PASSED",
                    "captcha_1": "PASSED",
                },
                follow=True,
            )
        finally:
            captcha_settings.CAPTCHA_TEST_MODE = False

        self.assertContains(response, _("Password reset email was sent"))

        # Verify mail is sent
        send_mail.assert_called_once()

        # Verify that reset password email will contain the username as a reminder
        email_template_name = send_mail.call_args_list[0][0][1]
        context = send_mail.call_args_list[0][0][2]
        email_body = loader.render_to_string(email_template_name, context)

        confirm_url = "/".join(
            email_body[email_body.find("http://") :].split("\n")[0].split("/")[3:]
        )

        # first GET the onfirmation page to set token into session
        response = self.client.get(f"/{confirm_url}", follow=True)
        self.assertContains(
            response,
            _(
                "Please enter your new password twice so we can verify you typed it in correctly"
            ),
        )

        # then POST the new password to the same URL as above
        response = self.client.post(
            # /accounts/passwordreset/confirm/<uid>/set-password/
            response.redirect_chain[0][0],
            {
                "new_password1": "Updated-passw0rd!",
                "new_password2": "Updated-passw0rd!",
            },
            follow=True,
        )

        self.assertContains(
            response, _("Your password has been set. You may go ahead and")
        )
