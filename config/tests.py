from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from .settings import (
    _resolve_debug_setting,
    _validate_production_security,
)


class ProductionDebugSettingTests(SimpleTestCase):
    def test_production_defaults_to_debug_disabled(self):
        self.assertFalse(_resolve_debug_setting(None, True))
        self.assertFalse(_resolve_debug_setting("false", True))

    def test_production_rejects_explicit_debug_enablement(self):
        with self.assertRaises(ImproperlyConfigured):
            _resolve_debug_setting("true", True)

    def test_development_defaults_to_debug_enabled(self):
        self.assertTrue(_resolve_debug_setting(None, False))

    def test_production_requires_a_strong_secret_and_explicit_hosts(self):
        with self.assertRaises(ImproperlyConfigured):
            _validate_production_security(
                "django-insecure-development-key",
                ["example.com"],
            )
        with self.assertRaises(ImproperlyConfigured):
            _validate_production_security("s" * 50, ["*"])

        _validate_production_security("s" * 50, ["example.com"])
