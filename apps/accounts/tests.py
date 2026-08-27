from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from rest_framework.test import APIClient


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="no-reply@ottertime.ru",
)
class RegistrationEmailTests(TestCase):
    """Проверяет письмо после создания аккаунта."""

    def test_registration_sends_welcome_email(self):
        """Успешная регистрация отправляет одно welcome-письмо."""
        response = APIClient().post(
            "/api/v1/auth/register/",
            {
                "email": "welcome@example.com",
                "password": "Qx7!zP2@mN9#",
                "first_name": "Иван",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["welcome@example.com"])
        self.assertIn("ОТТЕР", mail.outbox[0].subject)


class LoginAfterRegisterTests(TestCase):
    def test_login_accepts_same_password_and_mixed_case_email(self):
        client = APIClient()
        password = "Qx7!zP2@mN9#"
        register = client.post(
            "/api/v1/auth/register/",
            {"email": "Login.User@Example.COM", "password": password},
            format="json",
        )
        self.assertEqual(register.status_code, 201)

        login = client.post(
            "/api/v1/auth/login/",
            {"email": "LOGIN.USER@example.com", "password": password},
            format="json",
        )
        self.assertEqual(login.status_code, 200)
        self.assertIn("access", login.data["tokens"])

    def test_login_after_register_with_special_chars_password(self):
        client = APIClient()
        email = "sobirbobojonov20001@gmail.com"
        password = "05763104Sobir@"
        register = client.post(
            "/api/v1/auth/register/",
            {"email": email, "password": password},
            format="json",
        )
        self.assertEqual(register.status_code, 201)

        login = client.post(
            "/api/v1/auth/login/",
            {"email": email, "password": password},
            format="json",
        )
        self.assertEqual(login.status_code, 200)
        self.assertIn("access", login.data["tokens"])


class ProfileDeleteTests(TestCase):
    def test_delete_profile_removes_user(self):
        client = APIClient()
        password = "Qx7!zP2@mN9#"
        email = "delete-me@example.com"
        register = client.post(
            "/api/v1/auth/register/",
            {"email": email, "password": password},
            format="json",
        )
        self.assertEqual(register.status_code, 201)
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {register.data['tokens']['access']}")

        response = client.delete("/api/v1/profile/")
        self.assertEqual(response.status_code, 204)
        self.assertFalse(get_user_model().objects.filter(email=email).exists())

    def test_delete_profile_requires_auth(self):
        response = APIClient().delete("/api/v1/profile/")
        self.assertEqual(response.status_code, 401)


class ProfileDeleteTests(TestCase):
    def test_delete_profile_removes_user(self):
        client = APIClient()
        password = "Qx7!zP2@mN9#"
        email = "delete-me@example.com"
        register = client.post(
            "/api/v1/auth/register/",
            {"email": email, "password": password},
            format="json",
        )
        self.assertEqual(register.status_code, 201)
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {register.data['tokens']['access']}")

        response = client.delete("/api/v1/profile/")
        self.assertEqual(response.status_code, 204)
        self.assertFalse(get_user_model().objects.filter(email=email).exists())

    def test_delete_profile_requires_auth(self):
        response = APIClient().delete("/api/v1/profile/")
        self.assertEqual(response.status_code, 401)
