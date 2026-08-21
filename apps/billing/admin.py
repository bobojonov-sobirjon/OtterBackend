from django.contrib import admin, messages

from .models import Payment, RecurringConsent, Subscription, Tariff
from .services import revoke_premium, sync_premium_flags_from_subscription


@admin.register(Tariff)
class TariffAdmin(admin.ModelAdmin):
    list_display = (
        "code",
        "title",
        "price",
        "currency",
        "duration_days",
        "promo_days",
        "is_recurring",
        "rustore_product_id",
        "is_active",
        "sort_order",
    )
    list_filter = ("is_active", "is_recurring", "currency")
    search_fields = ("code", "title", "receipt_name", "rustore_product_id")
    # code задаётся вручную (monthly / yearly), не из русского title


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "tariff",
        "provider",
        "status",
        "promo_until",
        "premium_until",
        "promo_used",
        "recurring_enabled",
        "parent_invoice_id",
        "rustore_purchase_id",
    )
    list_filter = ("status", "provider", "recurring_enabled", "promo_used")
    search_fields = ("user__email", "rustore_purchase_id")
    raw_id_fields = ("user", "tariff")
    actions = ("action_revoke_premium",)

    @admin.action(description="Отключить Premium (очистить даты + синхронизировать настройки)")
    def action_revoke_premium(self, request, queryset):
        count = 0
        for sub in queryset.select_related("user"):
            revoke_premium(sub.user)
            count += 1
        self.message_user(
            request,
            f"Premium отключён у {count} подписок. Пользователь должен обновить приложение / перелогиниться.",
            level=messages.SUCCESS,
        )

    def save_model(self, request, obj, form, change):
        # Admin: status «Нет» / «Истекла» → сразу без Premium.
        if obj.status in {Subscription.Status.NONE, Subscription.Status.EXPIRED}:
            obj.promo_until = None
            obj.premium_until = None
            obj.recurring_enabled = False
        super().save_model(request, obj, form, change)
        sync_premium_flags_from_subscription(obj.user)


@admin.register(RecurringConsent)
class RecurringConsentAdmin(admin.ModelAdmin):
    list_display = ("user", "tariff", "agreed", "is_active", "agreed_at", "ip_address")
    list_filter = ("is_active", "agreed")
    search_fields = ("user__email", "offer_version")
    raw_id_fields = ("user", "tariff")


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = (
        "invoice_id",
        "user",
        "tariff",
        "provider",
        "amount",
        "kind",
        "channel",
        "status",
        "rustore_purchase_id",
        "paid_at",
        "created_at",
    )
    list_filter = ("status", "kind", "channel", "provider")
    search_fields = ("invoice_id", "user__email", "rustore_purchase_id")
    raw_id_fields = ("user", "tariff")
    readonly_fields = ("checkout_url", "raw_result", "created_at", "updated_at")
