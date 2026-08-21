from rest_framework import serializers

from .models import Payment, Subscription, Tariff


class TariffSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tariff
        fields = (
            "code",
            "title",
            "description",
            "price",
            "currency",
            "duration_days",
            "promo_days",
            "is_recurring",
            "rustore_product_id",
            "sort_order",
        )


class SubscriptionSerializer(serializers.ModelSerializer):
    tariff = TariffSerializer(read_only=True)
    is_premium = serializers.SerializerMethodField()
    trial_available = serializers.SerializerMethodField(
        help_text="Можно ли ещё раз запустить пробный период (один раз на аккаунт)."
    )

    class Meta:
        model = Subscription
        fields = (
            "status",
            "provider",
            "tariff",
            "promo_until",
            "premium_until",
            "promo_used",
            "trial_available",
            "recurring_enabled",
            "cancelled_at",
            "is_premium",
            "updated_at",
        )

    def get_is_premium(self, obj: Subscription) -> bool:
        return obj.is_premium_now

    def get_trial_available(self, obj: Subscription) -> bool:
        if obj.promo_used:
            return False
        if obj.is_premium_now:
            return False
        return True


class PremiumCheckoutSerializer(serializers.Serializer):
    tariff = serializers.SlugField()
    recurring_consent = serializers.BooleanField(required=False, default=False)
    offer_version = serializers.CharField(required=False, allow_blank=True, default="")


class PremiumTrialSerializer(serializers.Serializer):
    tariff = serializers.SlugField()
    recurring_consent = serializers.BooleanField(required=False, default=False)
    offer_version = serializers.CharField(required=False, allow_blank=True, default="")


class PaymentSerializer(serializers.ModelSerializer):
    tariff = serializers.SlugRelatedField(slug_field="code", read_only=True)

    class Meta:
        model = Payment
        fields = (
            "invoice_id",
            "tariff",
            "amount",
            "currency",
            "kind",
            "status",
            "channel",
            "provider",
            "rustore_purchase_id",
            "checkout_url",
            "paid_at",
            "created_at",
        )


class RobokassaSdkParamsSerializer(serializers.Serializer):
    merchant_login = serializers.CharField()
    invoice_id = serializers.IntegerField()
    out_sum = serializers.CharField()
    description = serializers.CharField()
    signature_value = serializers.CharField()
    culture = serializers.CharField()
    encoding = serializers.CharField()
    is_test = serializers.BooleanField()
    is_recurring = serializers.BooleanField()
    email = serializers.EmailField(required=False, allow_blank=True)
    receipt_json = serializers.CharField(required=False, allow_null=True)
    receipt = serializers.JSONField(required=False, allow_null=True)
    shp = serializers.DictField(child=serializers.CharField(), required=False, allow_null=True)


class MobileCheckoutResponseSerializer(serializers.Serializer):
    provider = serializers.CharField()
    payment = PaymentSerializer()
    sdk = RobokassaSdkParamsSerializer()


class RuStoreVerifySerializer(serializers.Serializer):
    productId = serializers.CharField(max_length=80)
    purchaseId = serializers.CharField(max_length=64)
    orderId = serializers.CharField(required=False, allow_blank=True, default="")
    packageName = serializers.CharField(required=False, allow_blank=True, default="")


class RuStoreRestoreSerializer(serializers.Serializer):
    productId = serializers.CharField(required=False, allow_blank=True, default="", max_length=80)
    purchaseId = serializers.CharField(required=False, allow_blank=True, default="", max_length=64)
    orderId = serializers.CharField(required=False, allow_blank=True, default="")
    packageName = serializers.CharField(required=False, allow_blank=True, default="")
