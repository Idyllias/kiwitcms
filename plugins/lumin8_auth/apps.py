from django.apps import AppConfig


class Lumin8AuthConfig(AppConfig):
    name = "lumin8_auth"
    default_auto_field = "django.db.models.BigAutoField"
    verbose_name = "Lumin8 access"

    # ready() is not overridden: nothing here may touch the database. The
    # "no administrator can sign in" warning runs lazily on the first web
    # request (lumin8_auth.middleware).
