import logging
import random
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import IntegrityError
from django.template.loader import render_to_string
from django.utils import timezone
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import permissions, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenRefreshView
from firebase_admin import auth as firebase_auth

from .models import PasswordResetRequest
from .emails import send_welcome_email
from .serializers import (
    ChangePasswordSerializer,
    GoogleLoginSerializer,
    ForgotPasswordConfirmSerializer,
    ForgotPasswordRequestSerializer,
    ForgotPasswordVerifyCodeSerializer,
    ProfileSerializer,
    LoginSerializer,
    RegistrationSerializer,
)
from .utils import verify_firebase_id_token


User = get_user_model()
logger = logging.getLogger(__name__)


def _generate_code() -> str:
    return f"{random.randint(0, 999999):06d}"


def _jwt_tokens_for_user(user) -> dict:
    refresh = RefreshToken.for_user(user)
    return {"refresh": str(refresh), "access": str(refresh.access_token)}


class TokenRefreshAPIView(TokenRefreshView):
    @extend_schema(
        tags=["Авторизация"],
        summary="Обновление access-токена",
        description=(
            "Принимает `refresh` токен и возвращает новый `access` токен. "
            "Если включена ротация refresh-токенов, в ответе также будет новый `refresh`."
        ),
        responses={
            200: OpenApiResponse(description="Токен успешно обновлён."),
            401: OpenApiResponse(description="Передан недействительный или просроченный refresh-токен."),
        },
    )
    def post(self, request, *args, **kwargs):
        return super().post(request, *args, **kwargs)


class РегистрацияAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(
        tags=["Авторизация"],
        summary="Регистрация пользователя",
        description=(
            "Создаёт новую учетную запись по email и паролю, "
            "после чего сразу возвращает JWT-токены для авторизации."
        ),
        request=RegistrationSerializer,
        responses={
            201: OpenApiResponse(description="Пользователь успешно создан."),
            400: OpenApiResponse(description="Ошибка валидации (например, email уже занят)."),
        },
    )
    def post(self, request):
        serializer = RegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            user = serializer.save()
        except IntegrityError:
            return Response(
                {"email": ["Пользователь с таким email уже существует"]},
                status=400,
            )
        send_welcome_email(user)
        tokens = _jwt_tokens_for_user(user)
        return Response({"user": ProfileSerializer(user).data, "tokens": tokens}, status=201)


class ВходAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(
        tags=["Авторизация"],
        summary="Вход по email и паролю",
        description="Проверяет email/пароль и возвращает пару JWT-токенов: `access` и `refresh`.",
        request=LoginSerializer,
        responses={
            200: OpenApiResponse(description="Авторизация успешна, токены выданы."),
            400: OpenApiResponse(description="Неверные учетные данные или ошибка валидации."),
        },
    )
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        tokens = _jwt_tokens_for_user(user)
        return Response({"tokens": tokens}, status=200)


class GoogleLoginAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(
        tags=["Авторизация"],
        summary="Вход через Google",
        description=(
            "Принимает `firebase_token` (Google/Firebase ID Token), "
            "валидирует его через Firebase Admin SDK, находит или создаёт пользователя "
            "и возвращает JWT-токены."
        ),
        request=GoogleLoginSerializer,
        responses={
            200: OpenApiResponse(description="Пользователь успешно авторизован через Google."),
            401: OpenApiResponse(description="Firebase-токен недействителен, отозван или просрочен."),
        },
    )
    def post(self, request):
        serializer = GoogleLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        id_token = serializer.validated_data["firebase_token"]

        try:
            decoded = verify_firebase_id_token(id_token)
        except firebase_auth.ExpiredIdTokenError:
            return Response(
                {"detail": "Firebase token expired. Please re-authenticate and send a fresh ID token."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        except firebase_auth.RevokedIdTokenError:
            return Response(
                {"detail": "Firebase token revoked. Please re-authenticate."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        except firebase_auth.InvalidIdTokenError:
            return Response(
                {"detail": "Invalid Firebase ID token."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        except Exception as e:
            # Any other verification/initialization errors shouldn't be 500 without context to client
            if getattr(settings, "DEBUG", False):
                return Response(
                    {
                        "detail": "Failed to verify Firebase token.",
                        "error": f"{type(e).__name__}: {e}",
                    },
                    status=status.HTTP_401_UNAUTHORIZED,
                )
            return Response({"detail": "Failed to verify Firebase token."}, status=status.HTTP_401_UNAUTHORIZED)
        email = decoded.get("email")
        if not email:
            return Response({"detail": "В токене отсутствует email"}, status=400)

        # Try to extract first/last name from Firebase claims.
        first_name = (decoded.get("given_name") or "").strip()
        last_name = (decoded.get("family_name") or "").strip()
        if not first_name and not last_name:
            full_name = (decoded.get("name") or "").strip()
            if full_name:
                parts = full_name.split()
                if len(parts) == 1:
                    first_name = parts[0]
                else:
                    first_name = parts[0]
                    last_name = " ".join(parts[1:])

        user, created = User.objects.get_or_create(
            email=email,
            defaults={
                "username": email,
                "first_name": first_name or None,
                "last_name": last_name or None,
            },
        )
        if created:
            user.set_unusable_password()
            user.save(update_fields=["password"])
            send_welcome_email(user)
        else:
            # If user exists but names are empty, fill them from Google.
            update_fields: list[str] = []
            if first_name and not (getattr(user, "first_name", "") or "").strip():
                user.first_name = first_name
                update_fields.append("first_name")
            if last_name and not (getattr(user, "last_name", "") or "").strip():
                user.last_name = last_name
                update_fields.append("last_name")
            if update_fields:
                user.save(update_fields=update_fields)

        tokens = _jwt_tokens_for_user(user)
        return Response({"tokens": tokens, "user": ProfileSerializer(user).data}, status=200)


class ПрофильAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    @extend_schema(
        tags=["Профиль"],
        summary="Получение профиля текущего пользователя",
        description="Возвращает данные текущего пользователя.",
        responses={200: ProfileSerializer},
    )
    def get(self, request):
        return Response(ProfileSerializer(request.user, context={"request": request}).data, status=200)

    @extend_schema(
        tags=["Профиль"],
        summary="Полное обновление профиля",
        description=(
            "Полностью обновляет профиль пользователя (`first_name`, `last_name`, `avatar`). "
            "Для загрузки аватара используйте `multipart/form-data`."
        ),
        request=ProfileSerializer,
        responses={200: ProfileSerializer},
    )
    def put(self, request):
        serializer = ProfileSerializer(instance=request.user, data=request.data, partial=False, context={"request": request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=200)

    @extend_schema(
        tags=["Профиль"],
        summary="Частичное обновление профиля",
        description=(
            "Частично обновляет поля профиля. "
            "Для обновления `avatar` используйте `multipart/form-data`."
        ),
        request=ProfileSerializer,
        responses={200: ProfileSerializer},
    )
    def patch(self, request):
        serializer = ProfileSerializer(
            instance=request.user,
            data=request.data,
            partial=True,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=200)

    @extend_schema(
        tags=["Профиль"],
        summary="Удаление аккаунта",
        description="Безвозвратно удаляет текущего пользователя и связанные данные.",
        responses={
            204: OpenApiResponse(description="Аккаунт удалён."),
            401: OpenApiResponse(description="Требуется авторизация."),
        },
    )
    def delete(self, request):
        user = request.user
        avatar = user.avatar
        user.delete()
        if avatar:
            avatar.delete(save=False)
        return Response(status=status.HTTP_204_NO_CONTENT)


class ChangePasswordAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [JSONParser]

    @extend_schema(
        tags=["Профиль"],
        summary="Смена пароля в профиле",
        description=(
            "Требуется Bearer access-токен. "
            "Принимает поле `new_password` и устанавливает новый пароль текущему пользователю."
        ),
        request=ChangePasswordSerializer,
        responses={
            200: OpenApiResponse(description="Пароль успешно обновлён."),
            400: OpenApiResponse(description="Новый пароль не прошёл проверку валидаторами."),
        },
    )
    def post(self, request):
        serializer = ChangePasswordSerializer(
            data=request.data,
            context={"user": request.user},
        )
        serializer.is_valid(raise_exception=True)
        request.user.set_password(serializer.validated_data["new_password"])
        request.user.save(update_fields=["password"])
        return Response({"detail": "Пароль обновлён"}, status=200)


class ЗабылиПарольЗапросAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(
        tags=["Восстановление пароля"],
        summary="Запросить код для сброса пароля",
        description=(
            "Отправляет 6-значный код на email для восстановления пароля. "
            "Если email не зарегистрирован, всё равно возвращает 200 "
            "для защиты от перебора пользователей."
        ),
        request=ForgotPasswordRequestSerializer,
        responses={200: OpenApiResponse(description="Запрос принят. Если email существует, код отправлен.")},
    )
    def post(self, request):
        serializer = ForgotPasswordRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]

        def _create_request_and_send(user):
            code = _generate_code()
            ttl = getattr(settings, "PASSWORD_RESET_CODE_TTL_SECONDS", 600)
            pr = PasswordResetRequest.objects.create(
                user=user,
                email=email,
                code=code,
                expires_at=timezone.now() + timedelta(seconds=ttl),
            )

            html = render_to_string("emails/password_reset.html", {"code": code, "email": email})
            try:
                send_mail(
                    subject="Код для сброса пароля",
                    message=f"Ваш код: {code}",
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[email],
                    html_message=html,
                    fail_silently=False,
                )
            except Exception:
                logger.exception("password_reset email failed email=%s", email)
                raise
            return pr

        try:
            user = User.objects.get(email=email)
            _create_request_and_send(user)
        except User.DoesNotExist:
            pass

        return Response({"detail": "Если email существует, код отправлен"}, status=200)


class ЗабылиПарольПроверкаКодаAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(
        tags=["Восстановление пароля"],
        summary="Проверка кода восстановления",
        description=(
            "Проверяет `email` и одноразовый код. "
            "Если код корректен и не истёк — возвращает `reset_token` "
            "для финального шага смены пароля."
        ),
        request=ForgotPasswordVerifyCodeSerializer,
        responses={
            200: OpenApiResponse(description="Код подтверждён, токен сброса выдан."),
            400: OpenApiResponse(description="Код неверный, уже использован или истёк."),
        },
    )
    def post(self, request):
        serializer = ForgotPasswordVerifyCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]
        code = serializer.validated_data["code"]

        def _find():
            return (
                PasswordResetRequest.objects.filter(email=email, code=code, used_at__isnull=True)
                .order_by("-created_at")
                .first()
            )

        pr = _find()
        if not pr or pr.is_expired:
            return Response({"detail": "Неверный код или срок истёк"}, status=400)

        return Response({"reset_token": str(pr.reset_token)}, status=200)


class ЗабылиПарольНовыйПарольAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(
        tags=["Восстановление пароля"],
        summary="Установка нового пароля",
        description=(
            "Финальный шаг восстановления: принимает `reset_token` и `new_password`, "
            "после чего устанавливает новый пароль."
        ),
        request=ForgotPasswordConfirmSerializer,
        responses={
            200: OpenApiResponse(description="Пароль успешно обновлён."),
            400: OpenApiResponse(description="Токен недействителен, использован или истёк."),
        },
    )
    def post(self, request):
        serializer = ForgotPasswordConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reset_token = serializer.validated_data["reset_token"]
        new_password = serializer.validated_data["new_password"]

        def _use_token():
            pr = PasswordResetRequest.objects.filter(reset_token=reset_token, used_at__isnull=True).first()
            if not pr or pr.is_expired:
                return None
            user = pr.user
            user.set_password(new_password)
            user.save(update_fields=["password"])
            pr.used_at = timezone.now()
            pr.save(update_fields=["used_at"])
            return user

        user = _use_token()
        if not user:
            return Response({"detail": "Токен недействителен или истёк"}, status=400)

        return Response({"detail": "Пароль обновлён"}, status=200)

