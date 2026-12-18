from django.contrib import admin

from .models import APIToken


@admin.register(APIToken)
class APITokenAdmin(admin.ModelAdmin):
    """Read-only view of API tokens. Only the short prefix is shown, never the
    hash or the raw token (which is never stored)."""

    list_display = ('token_prefix_display', 'name', 'user', 'scope', 'created_at',
                    'last_used_at', 'revoked_at')
    list_filter = ('scope',)
    search_fields = ('name', 'user__username', 'token_prefix')
    exclude = ('token_hash',)
    readonly_fields = ('user', 'name', 'token_prefix_display', 'scope', 'created_at',
                       'last_used_at', 'revoked_at')
    fields = readonly_fields

    @admin.display(description='Token')
    def token_prefix_display(self, obj):
        return obj.token_prefix + '…'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
