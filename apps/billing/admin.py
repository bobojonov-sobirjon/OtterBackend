from django.contrib import admin

from .models import Payment, RecurringConsent, Subscription, Tariff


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
        "recurring_enabled",
        "parent_invoice_id",
        "rustore_purchase_id",
    )
    list_filter = ("status", "provider", "recurring_enabled")
    search_fields = ("user__email", "rustore_purchase_id")
    raw_id_fields = ("user", "tariff")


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
