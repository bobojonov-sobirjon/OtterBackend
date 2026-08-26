"""Subscription / premium business logic (promo on our side)."""

from __future__ import annotations

import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import robokassa, rustore
from .models import Payment, RecurringConsent, Subscription, Tariff

logger = logging.getLogger(__name__)

# Sidebar tabs: free users must not get calendar/matrix/pomodoro in settings.
FREE_BOTTOM_TABS = ["tasks", "settings"]
PREMIUM_BOTTOM_TABS = ["tasks", "calendar", "matrix", "pomodoro", "settings"]


class BillingConflictError(Exception):
    """Business rule conflict (e.g. already has active premium)."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def get_or_create_subscription(user) -> Subscription:
    sub, _ = Subscription.objects.get_or_create(user=user)
    return sub


def user_has_active_premium(user) -> bool:
    """True if backend currently grants premium (any provider / trial)."""
    return get_or_create_subscription(user).is_premium_now


def revoke_premium(user) -> Subscription:
    """
    Hard-disable Premium for tests / admin.
    Status → expired, dates cleared, AppSettings synced to is_premium=False.
    """
    sub = get_or_create_subscription(user)
    sub.status = Subscription.Status.EXPIRED
    sub.promo_until = None
    sub.premium_until = None
    sub.recurring_enabled = False
    sub.cancelled_at = timezone.now()
    sub.save(
        update_fields=[
            "status",
            "promo_until",
            "premium_until",
            "recurring_enabled",
            "cancelled_at",
            "updated_at",
        ]
    )
    sync_app_settings_premium(user, is_premium=False, premium_until=None)
    logger.info("premium.revoked user=%s", getattr(user, "id", None))
    return sub


def sync_premium_flags_from_subscription(user) -> bool:
    """Keep AppSettings.is_premium in sync with Subscription.is_premium_now."""
    sub = get_or_create_subscription(user)
    desired = sub.is_premium_now
    sync_app_settings_premium(
        user,
        is_premium=desired,
        premium_until=sub.premium_until if desired else None,
    )
    return desired


def resolve_tariff_by_rustore_product(product_id: str) -> Tariff | None:
    return (
        Tariff.objects.filter(is_active=True, rustore_product_id=product_id)
        .exclude(rustore_product_id="")
        .first()
    )


def sync_app_settings_premium(user, *, is_premium: bool, premium_until=None, activated_at=None):
    from apps.planner.views import get_or_create_user_settings

    settings_obj = get_or_create_user_settings(user, sync_premium=False)
    settings_obj.is_premium = is_premium
    update_fields = ["is_premium"]
    if activated_at is not None:
        settings_obj.premium_activated_at = activated_at
        update_fields.append("premium_activated_at")
    if hasattr(settings_obj, "premium_until"):
        settings_obj.premium_until = premium_until
        update_fields.append("premium_until")

    # Web/Desktop read bottom_tabs for sidebar — strip premium sections when free.
    desired_tabs = list(PREMIUM_BOTTOM_TABS if is_premium else FREE_BOTTOM_TABS)
    if list(settings_obj.bottom_tabs or []) != desired_tabs:
        settings_obj.bottom_tabs = desired_tabs
        update_fields.append("bottom_tabs")

    settings_obj.save(update_fields=update_fields)
    return settings_obj


def _next_invoice_id() -> int:
    last = Payment.objects.order_by("-invoice_id").values_list("invoice_id", flat=True).first()
    return int(last or 100000) + 1


def record_consent(
    *,
    user,
    tariff: Tariff,
    offer_version: str = "",
    ip_address: str | None = None,
    user_agent: str = "",
) -> RecurringConsent:
    RecurringConsent.objects.filter(user=user, is_active=True).update(
        is_active=False,
        revoked_at=timezone.now(),
    )
    return RecurringConsent.objects.create(
        user=user,
        tariff=tariff,
        offer_version=offer_version or "",
        agreed=True,
        ip_address=ip_address,
        user_agent=user_agent or "",
        is_active=True,
    )


def start_promo(*, user, tariff: Tariff, consent: RecurringConsent | None = None) -> Subscription:
    """Вариант 2: промо-период на нашей стороне, без списания. Один раз на аккаунт."""
    if tariff.promo_days <= 0:
        raise ValueError("У тарифа нет промо-периода.")

    now = timezone.now()
    sub = get_or_create_subscription(user)
    if sub.promo_used:
        raise ValueError("Пробный период уже был использован.")
    if sub.status in {Subscription.Status.TRIAL, Subscription.Status.ACTIVE} and sub.is_premium_now:
        raise ValueError("Подписка уже активна.")

    sub.tariff = tariff
    sub.status = Subscription.Status.TRIAL
    sub.promo_until = now + timedelta(days=tariff.promo_days)
    sub.premium_until = sub.promo_until
    sub.promo_used = True
    sub.recurring_enabled = bool(tariff.is_recurring and consent is not None)
    sub.cancelled_at = None
    sub.save()

    sync_app_settings_premium(
        user,
        is_premium=True,
        premium_until=sub.premium_until,
        activated_at=now,
    )
    return sub


@transaction.atomic
def _prepare_checkout_payment(
    *,
    user,
    tariff: Tariff,
    recurring_consent: bool = False,
    offer_version: str = "",
    ip_address: str | None = None,
    user_agent: str = "",
    channel: str = Payment.Channel.WEB,
) -> tuple[Payment, bool]:
    """Создаёт pending-платёж. Возвращает (payment, use_robokassa_recurring)."""
    use_robokassa_recurring = bool(tariff.is_recurring and robokassa.recurring_enabled())

    if use_robokassa_recurring:
        if not recurring_consent:
            raise ValueError("Нужно согласие на автоматические списания (чекбокс).")
        record_consent(
            user=user,
            tariff=tariff,
            offer_version=offer_version,
            ip_address=ip_address,
            user_agent=user_agent,
        )
    elif tariff.is_recurring and recurring_consent:
        record_consent(
            user=user,
            tariff=tariff,
            offer_version=offer_version,
            ip_address=ip_address,
            user_agent=user_agent,
        )

    invoice_id = _next_invoice_id()
    kind = Payment.Kind.INITIAL if use_robokassa_recurring else Payment.Kind.ONE_TIME
    description = f"Otter Premium: {tariff.title}"
    shp = None

    payment = Payment.objects.create(
        user=user,
        tariff=tariff,
        invoice_id=invoice_id,
        amount=Decimal(tariff.price),
        currency=tariff.currency,
        kind=kind,
        status=Payment.Status.PENDING,
        description=description,
        channel=channel,
    )

    sub = get_or_create_subscription(user)
    sub.tariff = tariff
    sub.recurring_enabled = use_robokassa_recurring
    sub.save(update_fields=["tariff", "recurring_enabled", "updated_at"])

    return payment, use_robokassa_recurring


@transaction.atomic
def create_checkout_payment(
    *,
    user,
    tariff: Tariff,
    recurring_consent: bool = False,
    offer_version: str = "",
    ip_address: str | None = None,
    user_agent: str = "",
) -> tuple[Payment, dict[str, str]]:
    payment, use_robokassa_recurring = _prepare_checkout_payment(
        user=user,
        tariff=tariff,
        recurring_consent=recurring_consent,
        offer_version=offer_version,
        ip_address=ip_address,
        user_agent=user_agent,
        channel=Payment.Channel.WEB,
    )
    shp = None
    checkout_params = robokassa.build_checkout_params(
        out_sum=payment.amount,
        invoice_id=payment.invoice_id,
        description=payment.description,
        tariff=tariff,
        recurring=use_robokassa_recurring,
        user_email=getattr(user, "email", None),
        shp=shp,
    )
    payment.checkout_url = robokassa.checkout_url_from_params(checkout_params)
    payment.save(update_fields=["checkout_url", "updated_at"])
    return payment, checkout_params


@transaction.atomic
def create_mobile_sdk_payment(
    *,
    user,
    tariff: Tariff,
    recurring_consent: bool = False,
    offer_version: str = "",
    ip_address: str | None = None,
    user_agent: str = "",
) -> tuple[Payment, dict]:
    """Платёж для Robokassa Mobile SDK — параметры + подпись, без checkout_url."""
    payment, use_robokassa_recurring = _prepare_checkout_payment(
        user=user,
        tariff=tariff,
        recurring_consent=recurring_consent,
        offer_version=offer_version,
        ip_address=ip_address,
        user_agent=user_agent,
        channel=Payment.Channel.MOBILE_SDK,
    )
    sdk_params = robokassa.build_sdk_params(
        out_sum=payment.amount,
        invoice_id=payment.invoice_id,
        description=payment.description,
        tariff=tariff,
        recurring=use_robokassa_recurring,
        user_email=getattr(user, "email", None),
        shp=None,
    )
    return payment, sdk_params


@transaction.atomic
def apply_successful_payment(payment: Payment, raw: dict | None = None) -> Subscription:
    now = timezone.now()
    already_paid = payment.status == Payment.Status.PAID

    if not already_paid:
        payment.status = Payment.Status.PAID
        payment.paid_at = now
        if raw is not None:
            payment.raw_result = raw
        payment.save(update_fields=["status", "paid_at", "raw_result", "updated_at"])
    elif raw is not None:
        payment.raw_result = raw
        payment.save(update_fields=["raw_result", "updated_at"])

    tariff = payment.tariff
    sub = get_or_create_subscription(payment.user)
    sub.tariff = tariff
    sub.status = Subscription.Status.ACTIVE
    sub.cancelled_at = None
    sub.promo_until = None

    if payment.provider == Payment.Provider.RUSTORE:
        sub.provider = Subscription.Provider.RUSTORE
        sub.parent_invoice_id = None
        raw_body = payment.raw_result or {}
        sub.recurring_enabled = bool(raw_body.get("autoRenewing", True))
        sub.rustore_purchase_id = payment.rustore_purchase_id or ""
        sub.rustore_order_id = payment.rustore_order_id or ""
        sub.rustore_package_name = raw_body.get("packageName") or sub.rustore_package_name or ""
        if raw_body.get("expiryTimeMillis"):
            sub.premium_until = rustore.millis_to_datetime(raw_body.get("expiryTimeMillis"))
        elif tariff.duration_days == 0:
            sub.premium_until = None
        else:
            sub.premium_until = now + timedelta(days=tariff.duration_days)
    else:
        sub.provider = Subscription.Provider.ROBOKASSA
        if payment.kind in {Payment.Kind.INITIAL, Payment.Kind.ONE_TIME} and tariff.is_recurring:
            sub.parent_invoice_id = payment.invoice_id
            # Автосписание только если Robokassa recurring реально включён.
            sub.recurring_enabled = bool(robokassa.recurring_enabled())

        if tariff.duration_days == 0:
            sub.premium_until = None
        else:
            base = now
            if payment.kind == Payment.Kind.RECURRING and sub.premium_until and sub.premium_until > now:
                base = sub.premium_until
            sub.premium_until = base + timedelta(days=tariff.duration_days)

    sub.save()

    sync_app_settings_premium(
        payment.user,
        is_premium=True,
        premium_until=sub.premium_until,
        activated_at=None if already_paid else now,
    )
    return sub


def cancel_subscription(user) -> Subscription:
    sub = get_or_create_subscription(user)
    sub.recurring_enabled = False
    sub.cancelled_at = timezone.now()
    if sub.status == Subscription.Status.ACTIVE:
        sub.status = Subscription.Status.CANCELLED
    sub.save(update_fields=["recurring_enabled", "cancelled_at", "status", "updated_at"])

    RecurringConsent.objects.filter(user=user, is_active=True).update(
        is_active=False,
        revoked_at=timezone.now(),
    )
    return sub


@transaction.atomic
def create_recurring_charge(subscription: Subscription) -> Payment | None:
    if not robokassa.recurring_enabled():
        return None
    if not subscription.recurring_enabled or not subscription.parent_invoice_id or not subscription.tariff:
        return None
    tariff = subscription.tariff
    invoice_id = _next_invoice_id()
    description = f"Otter Premium (авто): {tariff.title}"
    shp = {"Shp_user": str(subscription.user_id), "Shp_tariff": tariff.code}
    payment = Payment.objects.create(
        user=subscription.user,
        tariff=tariff,
        invoice_id=invoice_id,
        previous_invoice_id=subscription.parent_invoice_id,
        amount=Decimal(tariff.price),
        currency=tariff.currency,
        kind=Payment.Kind.RECURRING,
        status=Payment.Status.PENDING,
        description=description,
    )
    ok, body = robokassa.charge_recurring(
        out_sum=payment.amount,
        invoice_id=invoice_id,
        previous_invoice_id=subscription.parent_invoice_id,
        description=description,
        tariff=tariff,
        shp=shp,
    )
    payment.raw_result = {"recurring_response": body}
    if not ok:
        payment.status = Payment.Status.FAILED
        payment.save(update_fields=["status", "raw_result", "updated_at"])
        subscription.status = Subscription.Status.PAST_DUE
        subscription.save(update_fields=["status", "updated_at"])
        return payment
    payment.save(update_fields=["raw_result", "updated_at"])
    return payment


def _refresh_rustore_subscription(sub: Subscription) -> bool:
    """Re-query RuStore and extend/expire. Returns True if still premium."""
    if not sub.rustore_purchase_id or not sub.tariff or not sub.tariff.rustore_product_id:
        return False
    package = sub.rustore_package_name or rustore.package_name()
    try:
        body = rustore.get_subscription(
            package_name=package,
            product_id=sub.tariff.rustore_product_id,
            purchase_id=sub.rustore_purchase_id,
        )
        rustore.assert_purchase_payable(body, expected_user_id=sub.user_id)
    except (rustore.RuStoreVerificationError, rustore.RuStoreError) as exc:
        logger.info("rustore.refresh_not_active user=%s err=%s", sub.user_id, exc)
        return False

    expiry = rustore.millis_to_datetime(body.get("expiryTimeMillis"))
    sub.premium_until = expiry
    sub.recurring_enabled = bool(body.get("autoRenewing"))
    if body.get("orderId"):
        sub.rustore_order_id = str(body.get("orderId"))
    if sub.recurring_enabled:
        sub.status = Subscription.Status.ACTIVE
        sub.cancelled_at = None
    else:
        sub.status = Subscription.Status.CANCELLED
        if not sub.cancelled_at:
            sub.cancelled_at = timezone.now()
    sub.provider = Subscription.Provider.RUSTORE
    sub.save()
    sync_app_settings_premium(
        sub.user,
        is_premium=True,
        premium_until=sub.premium_until,
        activated_at=None,
    )
    return True


@transaction.atomic
def verify_rustore_purchase(
    *,
    user,
    product_id: str,
    purchase_id: str,
    order_id: str = "",
    package_name: str = "",
) -> tuple[str, Subscription, Payment]:
    """
    Android flow (no checkout URL):
    Flutter Pay SDK purchase → backend verifies with RuStore → activate premium.
    Same outcome as Robokassa ResultURL success.
    """
    if not rustore.is_configured():
        raise rustore.RuStoreError("RuStore ещё не настроена на сервере (проверьте .env).")

    product_id = (product_id or "").strip()
    purchase_id = (purchase_id or "").strip()
    order_id = (order_id or "").strip()
    package = (package_name or "").strip() or rustore.package_name()

    if not product_id or not purchase_id:
        raise BillingConflictError("INVALID_PRODUCT", "productId и purchaseId обязательны.")

    expected_package = rustore.package_name()
    if expected_package and package != expected_package:
        raise BillingConflictError("VERIFICATION_FAILED", "Неверный packageName.")

    tariff = resolve_tariff_by_rustore_product(product_id)
    if not tariff:
        raise BillingConflictError("INVALID_PRODUCT", f"Неизвестный RuStore productId: {product_id}")

    # Idempotent: same purchase already paid for this user.
    existing = (
        Payment.objects.filter(
            provider=Payment.Provider.RUSTORE,
            rustore_purchase_id=purchase_id,
            status=Payment.Status.PAID,
        )
        .select_related("user")
        .first()
    )
    if existing and existing.user_id != user.id:
        raise BillingConflictError("VERIFICATION_FAILED", "Покупка уже привязана к другому аккаунту.")

    sub = get_or_create_subscription(user)
    if sub.is_premium_now and sub.status in {
        Subscription.Status.ACTIVE,
        Subscription.Status.CANCELLED,
        Subscription.Status.TRIAL,
    }:
        same_rustore = (
            sub.provider == Subscription.Provider.RUSTORE
            and sub.rustore_purchase_id
            and sub.rustore_purchase_id == purchase_id
        )
        if not same_rustore and not (existing and existing.user_id == user.id):
            raise BillingConflictError(
                "ACTIVE_SUBSCRIPTION_EXISTS",
                "У пользователя уже есть активная подписка.",
            )

    body = rustore.get_subscription(
        package_name=package,
        product_id=product_id,
        purchase_id=purchase_id,
    )
    rustore.assert_purchase_payable(body, expected_user_id=user.id)

    if body.get("orderId") and not order_id:
        order_id = str(body.get("orderId"))

    raw_result = {
        **body,
        "packageName": package,
        "productId": product_id,
        "purchaseId": purchase_id,
    }

    if existing and existing.user_id == user.id:
        existing.rustore_order_id = order_id or existing.rustore_order_id
        existing.tariff = tariff
        existing.raw_result = raw_result
        existing.save(update_fields=["rustore_order_id", "tariff", "raw_result", "updated_at"])
        sub = apply_successful_payment(existing, raw=raw_result)
        return "SUBSCRIPTION_RESTORED", sub, existing

    invoice_id = _next_invoice_id()
    payment = Payment.objects.create(
        user=user,
        tariff=tariff,
        invoice_id=invoice_id,
        amount=Decimal(tariff.price),
        currency=tariff.currency,
        kind=Payment.Kind.INITIAL if tariff.is_recurring else Payment.Kind.ONE_TIME,
        status=Payment.Status.PENDING,
        channel=Payment.Channel.RUSTORE,
        provider=Payment.Provider.RUSTORE,
        rustore_purchase_id=purchase_id,
        rustore_order_id=order_id,
        description=f"Otter Premium (RuStore): {tariff.title}",
        raw_result=raw_result,
    )

    sub = apply_successful_payment(payment, raw=payment.raw_result)

    if body.get("acknowledgementState") in (0, "0"):
        rustore.acknowledge_subscription(
            package_name=package,
            product_id=product_id,
            purchase_id=purchase_id,
        )

    return "SUBSCRIPTION_CREATED", sub, payment


@transaction.atomic
def restore_rustore_purchase(
    *,
    user,
    product_id: str = "",
    purchase_id: str = "",
    order_id: str = "",
    package_name: str = "",
) -> tuple[str, Subscription, Payment | None]:
    """Re-verify RuStore purchase and refresh premium dates."""
    sub = get_or_create_subscription(user)
    product_id = (product_id or "").strip() or (sub.tariff.rustore_product_id if sub.tariff else "")
    purchase_id = (purchase_id or "").strip() or (sub.rustore_purchase_id or "")
    package_name = (package_name or "").strip() or sub.rustore_package_name or rustore.package_name()

    if not purchase_id or not product_id:
        raise BillingConflictError("PURCHASE_NOT_FOUND", "Нет данных покупки для restore.")

    code, sub, payment = verify_rustore_purchase(
        user=user,
        product_id=product_id,
        purchase_id=purchase_id,
        order_id=order_id,
        package_name=package_name,
    )
    if code == "SUBSCRIPTION_CREATED":
        return "SUBSCRIPTION_RESTORED", sub, payment
    return code, sub, payment


def cancel_rustore_subscription(user, *, cancel_remote: bool = True) -> Subscription:
    """
    Turn off auto-renew. Premium stays until premium_until (same as Robokassa cancel).
    Optionally calls RuStore cancel API when configured.
    """
    sub = get_or_create_subscription(user)
    if sub.provider == Subscription.Provider.RUSTORE and cancel_remote and sub.rustore_purchase_id:
        if rustore.is_configured() and rustore.app_id():
            try:
                rustore.cancel_remote_subscription(purchase_id=sub.rustore_purchase_id)
            except rustore.RuStoreError:
                # Local cancel still applied; store may keep renewing until user cancels in RuStore.
                logger.exception("rustore.cancel_remote_failed user=%s", user.id)
    return cancel_subscription(user)


def refresh_expired_subscriptions() -> dict:
    """Промо/премиум истёк — обновляем статусы и инициируем recurring."""
    now = timezone.now()
    stats = {
        "trial_ended": 0,
        "expired": 0,
        "recurring_queued": 0,
        "rustore_refreshed": 0,
    }
    days_before = int(getattr(settings, "ROBOKASSA_RECURRING_DAYS_BEFORE", 1))

    for sub in Subscription.objects.filter(status=Subscription.Status.TRIAL, promo_until__lte=now):
        sub.status = Subscription.Status.PAST_DUE
        sub.save(update_fields=["status", "updated_at"])
        sync_app_settings_premium(sub.user, is_premium=False, premium_until=sub.promo_until)
        stats["trial_ended"] += 1

    for sub in Subscription.objects.filter(
        status__in=[Subscription.Status.ACTIVE, Subscription.Status.CANCELLED],
        premium_until__lte=now,
    ):
        if sub.premium_until is None:
            continue
        # RuStore renews on store side — re-verify before expiring.
        if (
            sub.provider == Subscription.Provider.RUSTORE
            and sub.rustore_purchase_id
            and sub.status == Subscription.Status.ACTIVE
        ):
            if _refresh_rustore_subscription(sub):
                stats["rustore_refreshed"] += 1
                continue
        if (
            sub.provider != Subscription.Provider.RUSTORE
            and sub.recurring_enabled
            and sub.parent_invoice_id
            and sub.status == Subscription.Status.ACTIVE
        ):
            payment = create_recurring_charge(sub)
            if payment:
                stats["recurring_queued"] += 1
            continue
        sub.status = Subscription.Status.EXPIRED
        sub.save(update_fields=["status", "updated_at"])
        sync_app_settings_premium(sub.user, is_premium=False, premium_until=sub.premium_until)
        stats["expired"] += 1
        logger.info("subscription.expired user=%s provider=%s", sub.user_id, sub.provider)

    horizon = now + timedelta(days=days_before)
    for sub in Subscription.objects.filter(
        status=Subscription.Status.ACTIVE,
        recurring_enabled=True,
        parent_invoice_id__isnull=False,
        premium_until__lte=horizon,
        premium_until__gt=now,
    ).exclude(provider=Subscription.Provider.RUSTORE):
        exists = Payment.objects.filter(
            user=sub.user,
            kind=Payment.Kind.RECURRING,
            status=Payment.Status.PENDING,
            created_at__gte=now - timedelta(days=1),
        ).exists()
        if exists:
            continue
        payment = create_recurring_charge(sub)
        if payment:
            stats["recurring_queued"] += 1

    return stats
