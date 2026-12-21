"""Deterministic unit tests for the Bot Bridge auth header validator.

Fixtures model the two repo surfaces this validator serves: the public repo
(``bsk`` key prefix) and the private repo (``bpk`` key prefix).  The extra
``adm`` prefix models an admin credential that must never be accepted by a
Bot Bridge route.  These cases back the Graded acceptance profile; every
fixture is synthetic test data written for the public repo test suite.
"""

import copy
import json

import pytest

from subnet_contracts.bot_bridge_auth_header_check import (
    ADMIN_SCOPE_SEGMENTS,
    AUTH_HEADER_NAMES,
    AUTHORIZATION_HEADER,
    FLAG_HEADERS,
    KEY_ID_HEADER,
    KEY_ID_MAX_LENGTH,
    KEY_ID_MIN_LENGTH,
    REASON_MESSAGES,
    REASON_ORDER,
    SCOPES,
    SCOPE_ADMIN,
    SCOPE_PREFIXES,
    SCOPE_PRIVATE_REPO,
    SCOPE_PUBLIC_REPO,
    SCHEME,
    SECRET_MAX_LENGTH,
    SECRET_MIN_LENGTH,
    TOKEN_PART_SEPARATOR,
    TRUTHY_FLAGS,
    AuthorityHeaderCheck,
    check_auth_header,
)

KEY_ID = "0123abcd"
SECRET = "A" * SECRET_MIN_LENGTH
SEP = TOKEN_PART_SEPARATOR
PUBLIC_TOKEN = SEP.join((SCOPE_PREFIXES[SCOPE_PUBLIC_REPO], KEY_ID, SECRET))
PRIVATE_TOKEN = SEP.join((SCOPE_PREFIXES[SCOPE_PRIVATE_REPO], KEY_ID, SECRET))
ADMIN_TOKEN = SEP.join((SCOPE_PREFIXES[SCOPE_ADMIN], KEY_ID, SECRET))


def _headers(value=None, **extra):
    """Return a header mapping with ``Authorization`` (when given) and extras."""
    headers = {}
    if value is not None:
        headers["Authorization"] = value
    headers.update(extra)
    return headers


def _check(value=None, expected_scope=None, **extra):
    return check_auth_header(_headers(value, **extra), expected_scope)


def _bearer(token):
    return f"{SCHEME} {token}"


# --- module surface ---------------------------------------------------------


def test_exports():
    from subnet_contracts import bot_bridge_auth_header_check as module

    assert set(module.__all__) == {
        "ADMIN_SCOPE_SEGMENTS",
        "AUTH_HEADER_NAMES",
        "AUTHORIZATION_HEADER",
        "FLAG_HEADERS",
        "KEY_ID_HEADER",
        "KEY_ID_MAX_LENGTH",
        "KEY_ID_MIN_LENGTH",
        "REASON_MESSAGES",
        "REASON_ORDER",
        "SCOPES",
        "SCOPE_ADMIN",
        "SCOPE_PREFIXES",
        "SCOPE_PRIVATE_REPO",
        "SCOPE_PUBLIC_REPO",
        "SCHEME",
        "SECRET_MAX_LENGTH",
        "SECRET_MIN_LENGTH",
        "TOKEN_PART_SEPARATOR",
        "TRUTHY_FLAGS",
        "AuthorityHeaderCheck",
        "check_auth_header",
    }
    assert all(hasattr(module, name) for name in module.__all__)


def test_scope_and_header_constants_are_consistent():
    assert SCOPES == ("public_repo", "private_repo")
    assert set(SCOPE_PREFIXES) == {"public_repo", "private_repo", "admin"}
    assert len(set(SCOPE_PREFIXES.values())) == 3
    assert SCOPE_PREFIXES[SCOPE_ADMIN] not in {
        SCOPE_PREFIXES[SCOPE_PUBLIC_REPO],
        SCOPE_PREFIXES[SCOPE_PRIVATE_REPO],
    }
    assert AUTHORIZATION_HEADER in AUTH_HEADER_NAMES
    assert KEY_ID_HEADER in AUTH_HEADER_NAMES
    assert set(FLAG_HEADERS) <= set(AUTH_HEADER_NAMES)
    assert AUTH_HEADER_NAMES == tuple(name.lower() for name in AUTH_HEADER_NAMES)


def test_reason_tables_agree_and_are_fixed_text():
    assert REASON_ORDER == tuple(REASON_MESSAGES)
    assert len(REASON_ORDER) == len(set(REASON_ORDER)) == len(REASON_MESSAGES)
    assert REASON_ORDER[0] == "ok"
    for code, message in REASON_MESSAGES.items():
        assert isinstance(code, str) and code
        assert isinstance(message, str) and message
        assert message == message.strip()


def test_result_type_is_frozen_and_json_serialisable():
    result = _check(_bearer(PUBLIC_TOKEN))
    assert isinstance(result, AuthorityHeaderCheck)
    with pytest.raises(AttributeError):
        result.ok = False
    assert json.loads(json.dumps(result.to_dict())) == result.to_dict()


# --- happy paths ------------------------------------------------------------


def test_public_repo_token_is_accepted():
    result = _check(_bearer(PUBLIC_TOKEN))
    assert result.ok is True
    assert result.reasons == ("ok",)
    assert result.messages == (REASON_MESSAGES["ok"],)
    assert result.scope == SCOPE_PUBLIC_REPO
    assert result.expected_scope is None
    assert result.to_dict() == {
        "ok": True,
        "reasons": ["ok"],
        "messages": [REASON_MESSAGES["ok"]],
        "scope": SCOPE_PUBLIC_REPO,
        "expected_scope": None,
    }


def test_private_repo_token_is_accepted():
    result = _check(_bearer(PRIVATE_TOKEN))
    assert result.ok is True
    assert result.scope == SCOPE_PRIVATE_REPO


@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER", "bEaReR"])
def test_bearer_scheme_is_case_insensitive(scheme):
    assert _check(f"{scheme} {PUBLIC_TOKEN}").ok is True


def test_public_repo_scope_accepts_only_its_prefix():
    assert _check(_bearer(PUBLIC_TOKEN), expected_scope=SCOPE_PUBLIC_REPO).ok is True
    result = _check(_bearer(PRIVATE_TOKEN), expected_scope=SCOPE_PUBLIC_REPO)
    assert result.ok is False
    assert result.reasons == ("wrong_key_prefix",)
    assert result.scope == SCOPE_PRIVATE_REPO


def test_private_repo_scope_accepts_only_its_prefix():
    assert _check(_bearer(PRIVATE_TOKEN), expected_scope=SCOPE_PRIVATE_REPO).ok is True
    result = _check(_bearer(PUBLIC_TOKEN), expected_scope=SCOPE_PRIVATE_REPO)
    assert result.ok is False
    assert result.reasons == ("wrong_key_prefix",)


def test_expected_scope_is_echoed():
    assert _check(_bearer(PUBLIC_TOKEN), expected_scope=SCOPE_PUBLIC_REPO).expected_scope == (
        SCOPE_PUBLIC_REPO
    )
    assert _check(_bearer(PUBLIC_TOKEN)).expected_scope is None


def test_header_names_are_matched_case_insensitively():
    for name in ("Authorization", "authorization", "AUTHORIZATION", "aUtHoRiZaTiOn"):
        result = check_auth_header({name: _bearer(PUBLIC_TOKEN)})
        assert result.ok is True
        assert result.scope == SCOPE_PUBLIC_REPO


def test_surrounding_spaces_around_authorization_value_are_ignored():
    bearer = _bearer(PUBLIC_TOKEN)
    for value in (f" {bearer}", f"{bearer} ", f"  {bearer}  "):
        assert _check(value).ok is True


def test_tab_whitespace_around_authorization_value_is_malformed():
    # Tabs are control characters and never valid inside an HTTP header value.
    for value in (f"\t{_bearer(PUBLIC_TOKEN)}", f"{_bearer(PUBLIC_TOKEN)}\t"):
        result = _check(value)
        assert result.ok is False
        assert "malformed_header" in result.reasons


def test_unrelated_headers_are_ignored():
    result = _check(
        _bearer(PUBLIC_TOKEN),
        **{
            "User-Agent": "bridge-client/1.0",
            "Accept": "application/json",
            "X-Request-Id": "abc-123",
        },
    )
    assert result.ok is True


def test_input_mapping_is_not_mutated():
    headers = {"Authorization": _bearer(PUBLIC_TOKEN), "X-Key-Id": KEY_ID}
    before = copy.deepcopy(headers)
    assert check_auth_header(headers).ok is True
    assert headers == before


def test_check_is_deterministic():
    headers = {"Authorization": _bearer(PRIVATE_TOKEN), "X-Key-Id": "ffffffff"}
    first = check_auth_header(headers, expected_scope=SCOPE_PRIVATE_REPO)
    for _ in range(5):
        assert check_auth_header(headers, expected_scope=SCOPE_PRIVATE_REPO) == first


# --- token shape ------------------------------------------------------------


@pytest.mark.parametrize(
    "key_id",
    [
        "0123abcd",
        "deadbeef",
        "a" * KEY_ID_MIN_LENGTH,
        "0" * KEY_ID_MAX_LENGTH,
        "0123456789abcdef",
    ],
)
def test_key_id_lengths_within_bounds_are_accepted(key_id):
    token = f"{SCOPE_PREFIXES[SCOPE_PUBLIC_REPO]}.{key_id}.{SECRET}"
    assert _check(_bearer(token)).ok is True


def test_key_id_lower_bound():
    assert KEY_ID_MIN_LENGTH == 8
    assert KEY_ID_MAX_LENGTH == 32
    assert _check(_bearer(f"bsk.{'a' * KEY_ID_MIN_LENGTH}.{SECRET}")).ok is True
    short = _check(_bearer(f"bsk.{'a' * (KEY_ID_MIN_LENGTH - 1)}.{SECRET}"))
    assert short.ok is False
    assert short.reasons == ("malformed_token",)


def test_key_id_upper_bound():
    assert _check(_bearer(f"bsk.{'a' * KEY_ID_MAX_LENGTH}.{SECRET}")).ok is True
    long_ = _check(_bearer(f"bsk.{'a' * (KEY_ID_MAX_LENGTH + 1)}.{SECRET}"))
    assert long_.ok is False
    assert long_.reasons == ("malformed_token",)


@pytest.mark.parametrize("key_id", ["ABCDEF12", "0123456G", "0123-abcd", "0123.abcd", " 0123abcd"])
def test_key_id_must_be_lowercase_hex(key_id):
    result = _check(_bearer(f"bsk.{key_id}.{SECRET}"))
    assert result.ok is False
    assert "malformed_token" in result.reasons


@pytest.mark.parametrize("secret", ["A" * SECRET_MIN_LENGTH, "a" * SECRET_MAX_LENGTH, "aB09-_" * 8])
def test_secret_characters_and_lengths_within_bounds_are_accepted(secret):
    assert _check(_bearer(f"bsk.{KEY_ID}.{secret}")).ok is True


def test_secret_lower_bound():
    assert SECRET_MIN_LENGTH == 32
    assert _check(_bearer(f"bsk.{KEY_ID}.{'A' * SECRET_MIN_LENGTH}")).ok is True
    short = _check(_bearer(f"bsk.{KEY_ID}.{'A' * (SECRET_MIN_LENGTH - 1)}"))
    assert short.ok is False
    assert short.reasons == ("malformed_token",)


def test_secret_upper_bound():
    assert SECRET_MAX_LENGTH == 128
    assert _check(_bearer(f"bsk.{KEY_ID}.{'A' * SECRET_MAX_LENGTH}")).ok is True
    long_ = _check(_bearer(f"bsk.{KEY_ID}.{'A' * (SECRET_MAX_LENGTH + 1)}"))
    assert long_.ok is False
    assert long_.reasons == ("malformed_token",)


@pytest.mark.parametrize("char", ["+", "/", "=", "!", " ", ".", "\u00e9"])
def test_secret_rejects_characters_outside_url_safe_alphabet(char):
    result = _check(_bearer(f"bsk.{KEY_ID}.{'A' * 31}{char}"))
    assert result.ok is False
    assert "malformed_token" in result.reasons


@pytest.mark.parametrize("char", ["+", "/", "=", "!", " "])
def test_secret_rejects_non_url_safe_characters_inside_the_secret(char):
    secret = "A" * 16 + char + "A" * 15
    result = _check(_bearer(f"bsk.{KEY_ID}.{secret}"))
    assert result.ok is False
    assert "malformed_token" in result.reasons


def test_token_with_too_few_segments_is_malformed():
    for token in (PUBLIC_TOKEN.rsplit(".", 1)[0], SCOPE_PREFIXES[SCOPE_PUBLIC_REPO], ""):
        result = _check(_bearer(token))
        assert result.ok is False
        assert "malformed_token" in result.reasons


def test_token_with_too_many_segments_is_malformed():
    result = _check(_bearer(f"{PUBLIC_TOKEN}.extra"))
    assert result.ok is False
    assert "malformed_token" in result.reasons
    assert result.scope is None


def test_token_without_dots_is_malformed():
    result = _check(_bearer("abcdefgh"))
    assert result.ok is False
    assert result.reasons == ("malformed_token",)
    assert result.scope is None


def test_secret_longer_than_the_upper_bound_is_malformed():
    token = f"bsk.{KEY_ID}.{'A' * (SECRET_MAX_LENGTH + 1)}"
    result = _check(_bearer(token))
    assert result.ok is False
    assert "malformed_token" in result.reasons


def test_overlong_authorization_value_is_malformed():
    # Far beyond any legal token shape: must fail closed, never raise.
    token = f"bsk.{KEY_ID}.{'A' * SECRET_MAX_LENGTH}" + "A" * 1000
    result = _check(_bearer(token))
    assert result.ok is False
    assert "malformed_token" in result.reasons


# --- unknown and wrong prefixes ---------------------------------------------


@pytest.mark.parametrize("prefix", ["zzz", "bs", "bskk", "pub", "priv", "sk", "BSK", "Bpk", ""])
def test_unknown_prefix_is_reported(prefix):
    token = f"{prefix}.{KEY_ID}.{SECRET}"
    result = _check(_bearer(token))
    assert result.ok is False
    assert "unknown_key_prefix" in result.reasons
    assert result.scope is None


def test_prefix_with_whitespace_is_malformed_before_prefix_check():
    result = _check(_bearer(f"b s.{KEY_ID}.{SECRET}"))
    assert result.ok is False
    assert "malformed_token" in result.reasons


def test_scope_prefix_maps_to_scope_name():
    assert _check(_bearer(PUBLIC_TOKEN)).scope == SCOPE_PUBLIC_REPO
    assert _check(_bearer(PRIVATE_TOKEN)).scope == SCOPE_PRIVATE_REPO


# --- admin token rejection --------------------------------------------------


def test_admin_prefix_is_rejected():
    result = _check(_bearer(ADMIN_TOKEN))
    assert result.ok is False
    assert "admin_token_rejected" in result.reasons
    assert "unknown_key_prefix" in result.reasons
    assert result.scope == SCOPE_ADMIN


@pytest.mark.parametrize("prefix", ["adm", "ADM", "Adm", "admin", "Admin", "administrator"])
def test_admin_like_prefixes_are_rejected_in_any_casing(prefix):
    result = _check(_bearer(f"{prefix}.{KEY_ID}.{SECRET}"))
    assert result.ok is False
    assert "admin_token_rejected" in result.reasons


@pytest.mark.parametrize("prefix", ["admin_", "adm_", "ADMIN_", "adm_admin"])
def test_admin_underscore_families_are_rejected(prefix):
    result = _check(_bearer(f"{prefix}{'a' * 30}"))
    assert result.ok is False
    assert "admin_token_rejected" in result.reasons


def test_admin_token_is_rejected_even_when_scope_matches_or_scope_is_absent():
    for expected_scope in (None, SCOPE_PUBLIC_REPO, SCOPE_PRIVATE_REPO):
        result = _check(_bearer(ADMIN_TOKEN), expected_scope=expected_scope)
        assert result.ok is False
        assert "admin_token_rejected" in result.reasons


def test_admin_token_is_rejected_for_admin_scope_name():
    # ``admin`` is not an accepted expected_scope value at all.
    with pytest.raises(ValueError):
        check_auth_header(_headers(_bearer(ADMIN_TOKEN)), expected_scope="admin")


def test_public_token_with_admin_shaped_key_id_is_rejected():
    result = _check(_bearer(f"bsk.adm12345.{SECRET}"))
    assert result.ok is False
    assert "admin_token_rejected" in result.reasons


def test_admin_token_segments_are_rejected():
    for token in (f"admin.{KEY_ID}.{SECRET}", f"administrator.{KEY_ID}.{SECRET}"):
        result = _check(_bearer(token))
        assert result.ok is False
        assert "admin_token_rejected" in result.reasons


@pytest.mark.parametrize(
    "token",
    [
        "adm-" + SECRET,
        "admin-" + SECRET,
        "admin:" + SECRET,
        "admin:" + f"{KEY_ID}.{SECRET}",
        "adm." + f"{KEY_ID}.{SECRET}",
        "admin." + f"{KEY_ID}.{SECRET}",
        "adm." + f"bsk.{KEY_ID}.{SECRET}",
    ],
)
def test_other_admin_prefix_forms_are_rejected(token):
    result = _check(_bearer(token))
    assert result.ok is False
    assert "admin_token_rejected" in result.reasons


def test_bare_admin_credentials_are_rejected():
    for token in ("admin_" + SECRET, "adm_" + SECRET, "ADMIN_" + SECRET, "admin", "ADMIN"):
        result = _check(_bearer(token))
        assert result.ok is False
        assert "admin_token_rejected" in result.reasons


def test_admin_authorization_scheme_is_rejected():
    result = _check(f"Admin {PUBLIC_TOKEN}")
    assert result.ok is False
    assert "admin_token_rejected" in result.reasons
    assert "unsupported_scheme" in result.reasons


def test_admin_marker_in_secret_does_not_cause_false_positive():
    secret = "admin" + "A" * (SECRET_MIN_LENGTH - 5)
    result = _check(_bearer(f"bsk.{KEY_ID}.{secret}"))
    assert result.ok is True
    assert result.reasons == ("ok",)


def test_random_secret_spelling_admin_words_is_still_valid():
    # The check is structural: only the prefix/key-id segments matter,
    # never the random secret text.
    for secret in ("root" + "a" * 28, "x" * 24 + "admin" + "x" * 3, "superuser" * 4):
        result = _check(_bearer(f"bsk.{KEY_ID}.{secret}"))
        assert result.ok is True


def test_public_and_private_tokens_are_never_admin_tokens():
    assert "admin_token_rejected" not in _check(_bearer(PUBLIC_TOKEN)).reasons
    assert "admin_token_rejected" not in _check(_bearer(PRIVATE_TOKEN)).reasons
    repo_prefixes = {SCOPE_PREFIXES[SCOPE_PUBLIC_REPO], SCOPE_PREFIXES[SCOPE_PRIVATE_REPO]}
    assert SCOPE_PREFIXES[SCOPE_ADMIN] not in repo_prefixes
    assert repo_prefixes.isdisjoint(ADMIN_SCOPE_SEGMENTS)


# --- authorization scheme and missing header --------------------------------


def test_missing_authorization_header():
    result = check_auth_header({})
    assert result.ok is False
    assert result.reasons == ("missing_authorization",)
    assert result.scope is None
    assert result.messages == (REASON_MESSAGES["missing_authorization"],)


def test_other_headers_present_without_authorization():
    result = check_auth_header({"User-Agent": "x", "X-Key-Id": KEY_ID})
    assert "missing_authorization" in result.reasons
    assert result.ok is False


@pytest.mark.parametrize(
    "value",
    ["Basic dXNlcjpwYXNz", "Token abc", "Digest abc", "ApiKey abc", "Bearerish abc", "x"],
)
def test_non_bearer_scheme_is_unsupported(value):
    result = _check(value)
    assert result.ok is False
    assert "unsupported_scheme" in result.reasons


def test_empty_authorization_value_is_unsupported_scheme():
    result = _check("")
    assert result.ok is False
    assert result.reasons == ("unsupported_scheme",)


def test_whitespace_only_authorization_value_is_unsupported_scheme():
    result = _check("   ")
    assert result.ok is False
    assert result.reasons == ("unsupported_scheme",)


@pytest.mark.parametrize("value", ["Bearer", "Bearer ", "bearer"])
def test_bearer_without_token_is_malformed(value):
    result = _check(value)
    assert result.ok is False
    assert "malformed_token" in result.reasons
    assert "unsupported_scheme" not in result.reasons


def test_bearer_with_extra_spaces_is_malformed():
    result = _check(f"Bearer  {PUBLIC_TOKEN}")
    assert result.ok is False
    assert "malformed_token" in result.reasons


def test_bearer_token_with_internal_whitespace_is_malformed():
    result = _check(f"Bearer {PUBLIC_TOKEN} extra")
    assert result.ok is False
    assert "malformed_token" in result.reasons


# --- companion headers ------------------------------------------------------


def test_key_id_header_matching_token_is_accepted():
    result = _check(_bearer(PUBLIC_TOKEN), **{KEY_ID_HEADER: KEY_ID})
    assert result.ok is True


def test_key_id_header_mismatch_is_reported():
    result = _check(_bearer(PUBLIC_TOKEN), **{KEY_ID_HEADER: "deadbeef"})
    assert result.ok is False
    assert result.reasons == ("key_id_mismatch",)
    assert result.scope == SCOPE_PUBLIC_REPO


def test_key_id_header_surrounding_whitespace_is_ignored():
    assert _check(_bearer(PUBLIC_TOKEN), **{KEY_ID_HEADER: f"  {KEY_ID}  "}).ok is True


def test_key_id_header_without_valid_token_is_mismatch():
    result = _check("Basic abc", **{KEY_ID_HEADER: KEY_ID})
    assert result.ok is False
    assert "key_id_mismatch" in result.reasons
    assert "unsupported_scheme" in result.reasons


def test_key_id_header_with_no_authorization_is_mismatch():
    result = check_auth_header({KEY_ID_HEADER: KEY_ID})
    assert result.ok is False
    assert "missing_authorization" in result.reasons
    assert "key_id_mismatch" in result.reasons


@pytest.mark.parametrize("flag", sorted(TRUTHY_FLAGS))
def test_true_admin_flag_is_rejected(flag):
    result = _check(_bearer(PUBLIC_TOKEN), **{"X-Bot-Bridge-Admin": flag})
    assert result.ok is False
    assert result.reasons == ("admin_header_present",)


@pytest.mark.parametrize("flag", ["TRUE", "Yes", "ON", "1"])
def test_admin_flag_is_case_insensitive(flag):
    result = _check(_bearer(PUBLIC_TOKEN), **{"X-Bot-Bridge-Admin": flag})
    assert result.ok is False
    assert "admin_header_present" in result.reasons


@pytest.mark.parametrize("flag", ["0", "false", "no", "off", "FALSE", "No", "OFF"])
def test_false_admin_flag_is_accepted(flag):
    result = _check(_bearer(PUBLIC_TOKEN), **{"X-Bot-Bridge-Admin": flag})
    assert result.ok is True


@pytest.mark.parametrize("flag", ["", "maybe", "2", "enabled", "null"])
def test_unrecognised_flag_value_is_malformed_header_value(flag):
    result = _check(_bearer(PUBLIC_TOKEN), **{"X-Bot-Bridge-Admin": flag})
    assert result.ok is False
    assert "malformed_header_value" in result.reasons


def test_unrecognised_repo_flag_value_is_malformed_header_value():
    for name in ("X-Bot-Bridge-Public-Repo", "X-Bot-Bridge-Private-Repo"):
        result = _check(_bearer(PUBLIC_TOKEN), **{name: "maybe"})
        assert result.ok is False
        assert "malformed_header_value" in result.reasons


def test_repo_flag_values_are_accepted_when_they_are_flags():
    result = _check(
        _bearer(PUBLIC_TOKEN),
        **{"X-Bot-Bridge-Public-Repo": "true", "X-Bot-Bridge-Private-Repo": "false"},
    )
    assert result.ok is True


def test_admin_flag_is_reported_even_when_authorization_is_missing():
    result = check_auth_header({"X-Bot-Bridge-Admin": "true"})
    assert result.ok is False
    assert "admin_header_present" in result.reasons
    assert "missing_authorization" in result.reasons


# --- malformed header names and values --------------------------------------


@pytest.mark.parametrize("bad", ["\r", "\n", "\x00", "\x1f", "\x7f", "\u2028", "\u2029"])
def test_control_characters_in_authorization_value_are_malformed(bad):
    result = _check(f"{_bearer(PUBLIC_TOKEN)}{bad}suffix")
    assert result.ok is False
    assert "malformed_header" in result.reasons


@pytest.mark.parametrize("bad", ["\r", "\n", "\x00"])
def test_control_characters_in_any_header_value_are_malformed(bad):
    result = _check(_bearer(PUBLIC_TOKEN), **{"X-Other": f"abc{bad}def"})
    assert result.ok is False
    assert "malformed_header" in result.reasons


def test_control_character_in_header_name_is_malformed():
    result = check_auth_header({"X-Odd\nName": "value", "Authorization": _bearer(PUBLIC_TOKEN)})
    assert result.ok is False
    assert "malformed_header" in result.reasons


def test_header_injection_attempt_through_authorization_is_rejected():
    injected = f"{_bearer(PUBLIC_TOKEN)}\r\nX-Bot-Bridge-Admin: true"
    result = _check(injected)
    assert result.ok is False
    assert "malformed_header" in result.reasons
    assert "admin_header_present" not in result.reasons


def test_duplicate_authorization_header_with_different_casing_is_rejected():
    headers = {"Authorization": _bearer(PUBLIC_TOKEN), "authorization": _bearer(PRIVATE_TOKEN)}
    result = check_auth_header(headers)
    assert result.ok is False
    assert "duplicate_header" in result.reasons


def test_duplicate_authorization_header_with_identical_value_is_accepted():
    token = _bearer(PUBLIC_TOKEN)
    result = check_auth_header({"Authorization": token, "authorization": token})
    assert result.ok is True


def test_duplicate_companion_header_is_rejected():
    headers = {
        "Authorization": _bearer(PUBLIC_TOKEN),
        KEY_ID_HEADER: KEY_ID,
        "X-Key-Id": "deadbeef",
    }
    result = check_auth_header(headers)
    assert result.ok is False
    assert "duplicate_header" in result.reasons


def test_duplicate_unrelated_header_is_ignored():
    headers = {
        "Authorization": _bearer(PUBLIC_TOKEN),
        "X-Trace": "one",
        "x-trace": "two",
    }
    assert check_auth_header(headers).ok is True


# --- invalid arguments ------------------------------------------------------


@pytest.mark.parametrize("headers", [None, [], ["Authorization"], "Authorization: x", 5, b"x"])
def test_non_mapping_headers_raise_type_error(headers):
    with pytest.raises(TypeError):
        check_auth_header(headers)


@pytest.mark.parametrize("name", [1, None, b"Authorization", ("a",)])
def test_non_string_header_name_raises_type_error(name):
    with pytest.raises(TypeError):
        check_auth_header({name: "value"})


@pytest.mark.parametrize("value", [None, 5, b"value", ["Bearer x"]])
def test_non_string_header_value_raises_type_error(value):
    with pytest.raises(TypeError):
        check_auth_header({"Authorization": value})


def test_empty_header_name_raises_value_error():
    with pytest.raises(ValueError):
        check_auth_header({"": "value"})


@pytest.mark.parametrize(
    "scope",
    ["admin", "PUBLIC_REPO", "public-repo", "", "unknown", 1, True, b"public_repo"],
)
def test_invalid_expected_scope_raises(scope):
    expected = TypeError if not isinstance(scope, str) else ValueError
    with pytest.raises(expected):
        check_auth_header(_headers(_bearer(PUBLIC_TOKEN)), expected_scope=scope)


def test_expected_scope_none_is_allowed():
    assert check_auth_header(_headers(_bearer(PUBLIC_TOKEN)), expected_scope=None).ok is True


def test_expected_scope_may_be_passed_by_keyword():
    result = check_auth_header(_headers(_bearer(PUBLIC_TOKEN)), expected_scope=SCOPE_PUBLIC_REPO)
    assert result.ok is True


# --- report shape -----------------------------------------------------------


def test_reasons_are_ordered_by_reason_order():
    result = _check("Basic abc", **{KEY_ID_HEADER: "x", "X-Bot-Bridge-Admin": "true"})
    assert result.reasons == tuple(code for code in REASON_ORDER if code in result.reasons)
    index = [REASON_ORDER.index(code) for code in result.reasons]
    assert index == sorted(index)


def test_messages_match_reasons_one_for_one():
    result = _check(_bearer(ADMIN_TOKEN))
    assert result.messages == tuple(REASON_MESSAGES[code] for code in result.reasons)
    assert len(result.messages) == len(result.reasons)


def test_empty_reasons_are_replaced_by_ok():
    result = _check(_bearer(PUBLIC_TOKEN))
    assert result.reasons == ("ok",)
    assert result.ok is True


def test_ok_is_true_exactly_when_reasons_are_ok():
    cases = [
        _bearer(PUBLIC_TOKEN),
        _bearer(PRIVATE_TOKEN),
        _bearer(ADMIN_TOKEN),
        "Basic abc",
        "",
    ]
    for value in cases:
        result = _check(value)
        assert result.ok is (result.reasons == ("ok",))


# --- secret material never leaks --------------------------------------------


def test_report_never_contains_token_material():
    token = f"bsk.{KEY_ID}.{SECRET}"
    result = _check(_bearer(token), **{KEY_ID_HEADER: "deadbeef"})
    rendered = json.dumps(result.to_dict()) + " ".join(result.messages)
    assert SECRET not in rendered
    assert KEY_ID not in rendered
    assert "deadbeef" not in rendered
    assert token not in rendered


def test_report_never_echoes_the_admin_token_or_key_id():
    result = _check(_bearer(ADMIN_TOKEN))
    rendered = json.dumps(result.to_dict())
    assert SECRET not in rendered
    assert KEY_ID not in rendered
    assert ADMIN_TOKEN not in rendered
    # The scope name may be reported, but never token material.
    assert result.scope == SCOPE_ADMIN


def test_messages_are_fixed_strings_not_formatted_inputs():
    result = _check("Bearer " + "x" * 50)
    assert all(message in REASON_MESSAGES.values() for message in result.messages)


# --- full scenario round-trips ---------------------------------------------


def test_scenarios_round_trip_through_json():
    scenarios = [
        (_headers(_bearer(PUBLIC_TOKEN)), None),
        (_headers(_bearer(PRIVATE_TOKEN)), SCOPE_PRIVATE_REPO),
        (_headers(_bearer(ADMIN_TOKEN)), None),
        (_headers("Basic abc"), None),
        ({}, None),
        (
            _headers(
                _bearer(PUBLIC_TOKEN),
                **{KEY_ID_HEADER: KEY_ID, "X-Bot-Bridge-Admin": "true"},
            ),
            SCOPE_PUBLIC_REPO,
        ),
    ]
    for headers, expected_scope in scenarios:
        result = check_auth_header(headers, expected_scope=expected_scope)
        restored = json.loads(json.dumps(result.to_dict()))
        assert restored == {
            "ok": result.ok,
            "reasons": list(result.reasons),
            "messages": list(result.messages),
            "scope": result.scope,
            "expected_scope": expected_scope,
        }
        assert restored["ok"] is (restored["reasons"] == ["ok"])


def test_multiple_findings_are_reported_together():
    result = _check(
        _bearer(ADMIN_TOKEN),
        expected_scope=SCOPE_PUBLIC_REPO,
        **{"X-Bot-Bridge-Admin": "true"},
    )
    assert result.ok is False
    assert "admin_token_rejected" in result.reasons
    assert "admin_header_present" in result.reasons
    # ``adm`` is a known (admin) prefix, so with an expected repo scope it is
    # a wrong prefix rather than an unknown one.
    assert "wrong_key_prefix" in result.reasons
    assert "unknown_key_prefix" not in result.reasons


def test_unknown_prefix_with_expected_scope_is_still_unknown():
    result = _check(
        _bearer(f"zzz.{KEY_ID}.{SECRET}"),
        expected_scope=SCOPE_PUBLIC_REPO,
    )
    assert result.ok is False
    assert "unknown_key_prefix" in result.reasons
    assert "wrong_key_prefix" not in result.reasons
