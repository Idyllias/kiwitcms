# These forms are not model-backed (an invitation spans the directory and the database,
# a service account spans two tables), so the ModelForm and label rules do not apply.
# pylint: disable=must-inherit-from-model-form,form-field-label-used

from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib.auth.models import Group
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from lumin8_auth import services
from lumin8_auth.models import SERVICE_ACCOUNT_DAYS
from lumin8_auth.permissions import ADMIN_GROUP


class UserChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.username} — {obj.email or '-'}"


def _group_queryset():
    return Group.objects.order_by("name")


class InviteForm(forms.Form):
    email = forms.EmailField(label=_("Email"), max_length=254)
    display_name = forms.CharField(
        label=_("Display name"), max_length=256, required=False
    )
    groups = forms.ModelMultipleChoiceField(
        label=_("Groups"), queryset=Group.objects.none(), required=True
    )
    existing_user = UserChoiceField(
        label=_("Link an existing account (optional)"),
        queryset=services.User.objects.none(),
        required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["groups"].queryset = _group_queryset()
        self.fields["existing_user"].queryset = services.linkable_users()
        if not self.is_bound:
            self.fields["groups"].initial = list(
                Group.objects.filter(name__in=settings.DEFAULT_GROUPS).values_list(
                    "pk", flat=True
                )
            )


class PersonAccessForm(forms.Form):
    ACTIONS = (
        ("save", _("Save groups")),
        ("remove", _("Remove access")),
        ("restore", _("Restore access")),
    )

    groups = forms.ModelMultipleChoiceField(
        label=_("Groups"), queryset=Group.objects.none(), required=False
    )
    action = forms.ChoiceField(choices=ACTIONS, initial="save")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["groups"].queryset = _group_queryset()


class ExpiryMixin:
    def expires_at(self):
        """None for "no expiry", otherwise the end of the chosen day."""
        if self.cleaned_data.get("no_expiry"):
            return None
        return services.end_of_day(self.cleaned_data["expires"])

    def clean(self):
        data = super().clean()
        if not data.get("no_expiry") and not data.get("expires"):
            self.add_error("expires", _("Choose a date or tick 'No expiry'"))
        return data


def _default_expiry_date():
    return (timezone.now() + timedelta(days=SERVICE_ACCOUNT_DAYS)).date()


class ServiceAccountForm(ExpiryMixin, forms.Form):
    name = forms.CharField(label=_("Name"), max_length=150)
    description = forms.CharField(
        label=_("Description"), max_length=256, required=False
    )
    groups = forms.ModelMultipleChoiceField(
        label=_("Groups"), queryset=Group.objects.none(), required=False
    )
    expires = forms.DateField(
        label=_("Password expires"),
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    no_expiry = forms.BooleanField(label=_("No expiry"), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["groups"].queryset = _group_queryset().exclude(name=ADMIN_GROUP)
        if not self.is_bound:
            self.fields["expires"].initial = _default_expiry_date()
            self.fields["groups"].initial = list(
                Group.objects.filter(name__in=settings.DEFAULT_GROUPS).values_list(
                    "pk", flat=True
                )
            )


class ServiceAccountChangeForm(ExpiryMixin, forms.Form):
    ACTIONS = (("save", _("Save")), ("disable", _("Disable")), ("enable", _("Enable")))

    groups = forms.ModelMultipleChoiceField(
        label=_("Groups"), queryset=Group.objects.none(), required=False
    )
    expires = forms.DateField(
        label=_("Password expires"),
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    no_expiry = forms.BooleanField(label=_("No expiry"), required=False)
    action = forms.ChoiceField(choices=ACTIONS, initial="save")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["groups"].queryset = _group_queryset().exclude(name=ADMIN_GROUP)

    def clean(self):
        if self.data.get("action") in ("disable", "enable"):
            return forms.Form.clean(self)
        return super().clean()


class RotateForm(ExpiryMixin, forms.Form):
    expires = forms.DateField(
        label=_("New password expires"),
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    no_expiry = forms.BooleanField(label=_("No expiry"), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound:
            self.fields["expires"].initial = _default_expiry_date()
