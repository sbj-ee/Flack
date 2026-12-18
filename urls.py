from django.contrib import admin
from django.urls import path
from chat import views
from chat import invites as invite_views
from chat import pwa
from chat.media_views import protected_media
from chat.forms import ThrottledAuthenticationForm
from django.contrib.auth import views as auth_views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('health/', views.health, name='health'),
    # PWA: public so browsers/OS installers can fetch them without a session.
    path('manifest.webmanifest', pwa.manifest, name='pwa_manifest'),
    path('sw.js', pwa.service_worker, name='pwa_service_worker'),
    path('offline/', pwa.offline, name='pwa_offline'),
    # Web Push subscriptions (login + CSRF required).
    path('api/push/config/', pwa.push_config, name='push_config'),
    path('api/push/subscribe/', pwa.push_subscribe, name='push_subscribe'),
    path('api/push/unsubscribe/', pwa.push_unsubscribe, name='push_unsubscribe'),
    path('login/', auth_views.LoginView.as_view(
        template_name='chat/login.html',
        authentication_form=ThrottledAuthenticationForm,
    ), name='login'),
    path('register/', views.register, name='register'),
    path('invite/<str:token>/', invite_views.invite_landing, name='invite_landing'),
    path('age-gate/', views.age_gate, name='age_gate'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('', views.channel_list, name='channel_list'),
    path('chat/<int:channel_id>/', views.chat_room, name='chat_room'),
    path('chat/<int:channel_id>/older/', views.load_older_messages, name='load_older_messages'),
    path('chat/<int:channel_id>/mute/', views.toggle_mute, name='toggle_mute'),
    path('create_channel/', views.create_channel, name='create_channel'),
    path('chat/<int:channel_id>/edit/', views.edit_channel, name='edit_channel'),
    path('chat/<int:channel_id>/delete/', views.delete_channel, name='delete_channel'),
    path('send_message/', views.send_message, name='send_message'),
    path('custom_admin/', views.custom_admin, name='custom_admin'),
    path('custom_admin/action/', views.admin_action, name='admin_action'),
    path('custom_admin/group_action/', views.admin_group_action, name='admin_group_action'),
    path('custom_admin/request_action/', views.admin_request_action, name='admin_request_action'),
    path('groups/request/', views.request_group_access, name='request_group_access'),
    path('custom_admin/channel_action/', views.admin_channel_action, name='admin_channel_action'),
    path('custom_admin/geofence_action/', views.admin_geofence_action, name='admin_geofence_action'),
    path('custom_admin/invites/create/', invite_views.admin_invite_create, name='admin_invite_create'),
    path('custom_admin/invites/<int:invite_id>/revoke/', invite_views.admin_invite_revoke, name='admin_invite_revoke'),
    path('custom_admin/webhooks/create/', views.admin_webhook_create, name='admin_webhook_create'),
    path('custom_admin/webhooks/<int:webhook_id>/toggle/', views.admin_webhook_toggle, name='admin_webhook_toggle'),
    path('custom_admin/webhooks/<int:webhook_id>/delete/', views.admin_webhook_delete, name='admin_webhook_delete'),
    path('message/<int:message_id>/replies/', views.get_replies, name='get_replies'),
    path('dm/start/<int:user_id>/', views.start_dm, name='start_dm'),
    path('contacts/toggle/<int:user_id>/', views.toggle_contact, name='toggle_contact'),
    path('profile/', views.profile_settings, name='profile_settings'),
    path('bookmarks/', views.bookmarks, name='bookmarks'),
    path('user/<int:user_id>/info/', views.user_info, name='user_info'),
    path('search/', views.search_messages, name='search_messages'),
    path('channels/quick/', views.quick_switch_channels, name='quick_switch_channels'),
    # Uploaded media: login + channel-access checked, never served statically.
    path('media/<path:path>', protected_media, name='protected_media'),
]
