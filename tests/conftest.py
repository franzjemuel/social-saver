import os
os.environ.setdefault("TELEGRAM_BOT_TOKEN","123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
os.environ.setdefault("DATABASE_URL","postgresql://postgres:postgres@127.0.0.1:54322/postgres")

import pytest


@pytest.fixture(autouse=True)
def allow_every_job_type(monkeypatch):
    """Most tests cover behavior behind the allowlist, so open it for them.

    Paid switches stay off. tests/test_job_policy.py covers the real defaults.
    """
    from core.config import settings
    from core.job_policy import JOB_TYPES
    monkeypatch.setattr(settings, "allowed_job_types", ",".join(JOB_TYPES))


@pytest.fixture
def paid_providers_on(monkeypatch):
    from core.paid_providers import switches
    for name in type(switches).model_fields:
        monkeypatch.setattr(switches, name, True)
