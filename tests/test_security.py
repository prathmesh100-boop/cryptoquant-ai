import pytest

from cryptoquant.security import (RateLimiter, Vault, VaultError, check_password_policy, decode_token,
                                  generate_master_key, hash_password, issue_token, verify_password)


def test_password_hash_roundtrip_and_salting():
    a, b = hash_password("Correct-Horse-9"), hash_password("Correct-Horse-9")
    assert a != b and verify_password("Correct-Horse-9", a) and not verify_password("wrong", a)
    assert not verify_password("x", "garbage")


def test_password_policy():
    assert check_password_policy("short1A")
    assert check_password_policy("aaaaaaaaaaaa")
    assert check_password_policy("Str0ng-Passw0rd!") is None


def test_jwt_rejects_forged_expired_and_wrong_secret():
    tok = issue_token("s" * 32, 5, 2)
    assert decode_token("s" * 32, tok) == {"uid": 5, "tv": 2}
    assert decode_token("x" * 32, tok) is None
    assert decode_token("s" * 32, issue_token("s" * 32, 5, 2, ttl_minutes=-1)) is None
    assert decode_token("s" * 32, tok[:-3] + "abc") is None


def test_vault_binds_ciphertext_to_owner_and_purpose_and_rotates():
    k1, k2 = generate_master_key(), generate_master_key()
    v = Vault(k1)
    tok = v.encrypt("secret", 7, "api_secret")
    assert v.decrypt(tok, 7, "api_secret") == "secret"
    with pytest.raises(VaultError):
        v.decrypt(tok, 8, "api_secret")          # copied onto another user's row
    with pytest.raises(VaultError):
        v.decrypt(tok, 7, "api_key")
    with pytest.raises(VaultError):
        Vault(k2).decrypt(tok, 7, "api_secret")  # wrong master key
    v2 = Vault(f"{k2},{k1}")                     # rotation: new key first, old key still readable
    assert v2.decrypt(v2.rotate(tok), 7, "api_secret") == "secret"
    assert Vault(k2).decrypt(v2.rotate(tok), 7, "api_secret") == "secret"


def test_rate_limiter_window():
    t = [0.0]
    rl = RateLimiter(2, 10, clock=lambda: t[0])
    assert rl.allow("ip") and rl.allow("ip") and not rl.allow("ip")
    t[0] = 11
    assert rl.allow("ip")
