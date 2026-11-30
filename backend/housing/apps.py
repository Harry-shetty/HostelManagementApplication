from django.apps import AppConfig


class HousingConfig(AppConfig):
    name = 'housing'

    def ready(self):
        import housing.signals  # noqa: F401
