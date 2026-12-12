# mounted at ^lumin8_auth/ by the kiwitcms.plugins entry point (tcms/urls.py)
from django.urls import path

from lumin8_auth import views

urlpatterns = [
    path("signed-out/", views.signed_out, name="lumin8-auth-signed-out"),
    path("access/", views.access_index, name="lumin8-auth-access"),
    path("access/invite/", views.invite, name="lumin8-auth-invite"),
    path(
        "access/directory-search/",
        views.directory_search,
        name="lumin8-auth-directory-search",
    ),
    path(
        "access/invitations/<int:pk>/resend/",
        views.invitation_resend,
        name="lumin8-auth-invitation-resend",
    ),
    path(
        "access/invitations/<int:pk>/cancel/",
        views.invitation_cancel,
        name="lumin8-auth-invitation-cancel",
    ),
    path("access/people/<int:user_id>/", views.person, name="lumin8-auth-person"),
    path("access/bulk-invite/", views.bulk_invite_page, name="lumin8-auth-bulk-invite"),
    path(
        "access/bulk-invite/batch/",
        views.bulk_invite_batch,
        name="lumin8-auth-bulk-invite-batch",
    ),
    path(
        "access/service-accounts/new/",
        views.service_account_new,
        name="lumin8-auth-service-account-new",
    ),
    path(
        "access/service-accounts/<int:pk>/",
        views.service_account_detail,
        name="lumin8-auth-service-account",
    ),
    path(
        "access/service-accounts/<int:pk>/rotate/",
        views.service_account_rotate,
        name="lumin8-auth-service-account-rotate",
    ),
    path(
        "access/service-accounts/<int:pk>/delete/",
        views.service_account_delete,
        name="lumin8-auth-service-account-delete",
    ),
]
