"""Pytest configuration ensuring Celery tasks run eagerly against the test DB."""
import pytest


@pytest.fixture(autouse=True)
def _celery_eager(settings):
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.CELERY_TASK_EAGER_PROPAGATES = True
    try:
        from config.celery import app as celery_app

        prev_eager = celery_app.conf.task_always_eager
        prev_prop = celery_app.conf.task_eager_propagates
        celery_app.conf.task_always_eager = True
        celery_app.conf.task_eager_propagates = True
        try:
            yield
        finally:
            celery_app.conf.task_always_eager = prev_eager
            celery_app.conf.task_eager_propagates = prev_prop
    except Exception:
        yield
