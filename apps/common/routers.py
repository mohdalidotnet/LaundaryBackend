"""Database router that forbids migrations for every app that maps existing tables."""

PROTECTED_APPS = {"common", "accounts", "administration", "customers", "operations"}


class ExistingSchemaRouter:
    def allow_migrate(self, db, app_label, model_name=None, **hints):
        if app_label in PROTECTED_APPS:
            return False
        return None
