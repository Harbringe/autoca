"""Everything the admin serves. The firm app's URLconf (config.urls) never includes this."""

from django.urls import path, re_path

from core import views as session
from platform_admin import views

UUID = "[0-9a-f-]{36}"

urlpatterns = [
    path("healthz", session.healthz),
    path("auth/csrf/", session.csrf),
    path("auth/login/", session.login_view),
    path("auth/logout/", session.logout_view),
    path("auth/mfa/setup/", session.mfa_setup, name="mfa-setup"),
    path("auth/mfa/verify/", session.mfa_verify, name="mfa-verify"),
    path("admin-api/me", views.me),
    path("admin-api/firms", views.firms),
    path("admin-api/firms/<uuid:firm_id>", views.firm_detail),
    path("admin-api/firms/<uuid:firm_id>/disable", views.firm_disable),
    path("admin-api/firms/<uuid:firm_id>/limits", views.firm_limits),
    path("admin-api/jobs", views.jobs),
    path("admin-api/usage", views.usage),
    path("admin-api/firms/<uuid:firm_id>/usage", views.firm_usage),
    path("admin-api/firms/<uuid:firm_id>/rename", views.firm_rename),
    path("admin-api/firms/<uuid:firm_id>/enable", views.firm_enable),
    path("admin-api/firms/<uuid:firm_id>/invites", views.invites),
    re_path(rf"^admin-api/firms/(?P<firm_id>{UUID})/invites/(?P<invite_id>{UUID})/(?P<step>reissue|revoke)$", views.invite_step),
    re_path(rf"^admin-api/firms/(?P<firm_id>{UUID})/members/(?P<member_id>{UUID})/(?P<step>role|disable|enable|remove|make-owner)$",
            views.member_step),
    path("admin-api/users/<uuid:user_id>/reset-password", views.reset_password),
    path("admin-api/users/<uuid:user_id>/reset-two-step", views.reset_two_step),
    path("admin-api/people", views.people),
    path("admin-api/activity", views.activity),
]
