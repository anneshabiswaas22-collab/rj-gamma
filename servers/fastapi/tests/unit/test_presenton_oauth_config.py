from utils.get_env import get_presenton_oauth_issuer


def test_issuer_is_unconfigured_by_default(monkeypatch):
    monkeypatch.delenv("PRESENTON_OAUTH_ISSUER", raising=False)
    assert get_presenton_oauth_issuer() == ""


def test_issuer_can_be_configured(monkeypatch):
    monkeypatch.setenv("PRESENTON_OAUTH_ISSUER", " https://oauth.example.test/ ")
    assert get_presenton_oauth_issuer() == "https://oauth.example.test"
