"""URL configuration. Routes are added by the increments that build the screens.

``/static/`` is served by WhiteNoise (API-002) and ``/healthz`` by the WSGI wrapper (API-001);
neither is routed here.
"""

from django.urls import URLPattern, URLResolver, path

from accounts import views as account_views
from attachments import views as attachment_views
from audit import views as audit_views
from items import views as item_views
from usermgmt import actions as usermgmt_actions
from usermgmt import status as usermgmt_status
from usermgmt import views as usermgmt_views

# Account routes (MOD-004). The URL names ``login``, ``login_code`` and ``logout`` are
# the public ones of ``DenyByDefaultMiddleware``; every other view declares ``@policy``.
urlpatterns: list[URLPattern | URLResolver] = [
    path("login", account_views.login_view, name="login"),
    path("login/code", account_views.login_code_view, name="login_code"),
    path("logout", account_views.logout_view, name="logout"),
    path("account/password", account_views.change_password, name="change_own_password"),
    path("account/mfa/enrol", account_views.enrol_mfa, name="enrol_mfa"),
    path(
        "account/sessions/end-others",
        account_views.end_other_sessions,
        name="end_other_sessions",
    ),
    # Items (MOD-006, INC-07): list, capture, view, edit. Each view declares its policy action.
    path("", item_views.item_list, name="home"),
    path("items/", item_views.item_list, name="item_list"),
    path("items/new", item_views.item_capture, name="item_capture"),
    path("items/<int:item_id>/", item_views.item_view, name="item_view"),
    path("items/<int:item_id>/edit", item_views.item_edit, name="item_edit"),
    path("items/<int:item_id>/status", item_views.item_status, name="item_status"),
    path("items/<int:item_id>/priority", item_views.item_priority, name="item_priority"),
    path("items/<int:item_id>/assignee", item_views.item_assignee, name="item_assignee"),
    path("items/<int:item_id>/rank", item_views.item_rank, name="item_rank"),
    path("items/<int:item_id>/move", item_views.item_move, name="item_move"),
    # Attachments (MOD-007): upload (INC-10), inline, download and remove (INC-11).
    path(
        "items/<int:item_id>/attachments",
        attachment_views.attachment_upload,
        name="attachment_upload",
    ),
    path(
        "items/<int:item_id>/attachments/<int:att_id>/inline",
        attachment_views.attachment_inline,
        name="attachment_inline",
    ),
    path(
        "items/<int:item_id>/attachments/<int:att_id>/download",
        attachment_views.attachment_download,
        name="attachment_download",
    ),
    path(
        "items/<int:item_id>/attachments/<int:att_id>/remove",
        attachment_views.attachment_remove,
        name="attachment_remove",
    ),
    # Admin user screens (MOD-005); each view declares the ``manage_users`` policy action.
    path("manage/users/", usermgmt_views.user_list, name="user_list"),
    path("manage/users/new", usermgmt_views.user_create, name="user_create"),
    path("manage/users/<int:user_id>/role", usermgmt_views.user_role, name="user_role"),
    # Admin status screen (API-032, INC-13): backup warning and restore history.
    path("manage/status", usermgmt_status.status_view, name="admin_status"),
    # Audit viewer (MOD-009, INC-12): Admin only, declared with the ``read_audit`` action.
    path("manage/audit", audit_views.audit_log, name="audit_log"),
    # Confirmation page and the actions (INC-06, API-025 to API-030, API-047).
    path(
        "manage/users/<int:user_id>/confirm/<str:action>",
        usermgmt_actions.user_confirm,
        name="user_confirm",
    ),
    path("manage/users/<int:user_id>/disable", usermgmt_actions.user_disable, name="user_disable"),
    path("manage/users/<int:user_id>/enable", usermgmt_actions.user_enable, name="user_enable"),
    path(
        "manage/users/<int:user_id>/reset-password",
        usermgmt_actions.user_reset_password,
        name="user_reset_password",
    ),
    path(
        "manage/users/<int:user_id>/reset-mfa",
        usermgmt_actions.user_reset_mfa,
        name="user_reset_mfa",
    ),
    path("manage/users/<int:user_id>/unlock", usermgmt_actions.user_unlock, name="user_unlock"),
    path(
        "manage/users/<int:user_id>/anonymise",
        usermgmt_actions.user_anonymise,
        name="user_anonymise",
    ),
]

handler400 = "tracker.errors.handler400"
handler403 = "tracker.errors.handler403"
handler404 = "tracker.errors.handler404"
handler500 = "tracker.errors.handler500"
