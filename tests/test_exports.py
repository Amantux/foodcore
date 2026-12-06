"""The private export directory and one-time export token: 0700/0600, single-use, expiry."""
import json
import logging
import stat

import pytest

from foodcore.exports import (
    EXPORT_FILENAME,
    TOKEN_TTL_SECONDS,
    ExportTokenError,
    ExportTokenStore,
    consume_export_token,
    export_directory,
    export_token_path,
    generate_token,
    issue_export_token,
    write_private_file,
)

#: The one generic failure every unusable export token surfaces with. A replayed,
#: an expired and a never-issued token all answer identically — no state-specific
#: detail — so the caller cannot probe or echo its way into an answer.
GENERIC_TOKEN_FAILURE = "the export token is no longer valid"


def test_the_export_directory_is_private_and_the_file_is_owner_only(tmp_path):
    directory = export_directory(tmp_path)
    assert directory == tmp_path / "exports"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700

    target = directory / EXPORT_FILENAME
    assert write_private_file(target, "{}") == target
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    # The export file name is neutral: no token value in the path.
    assert EXPORT_FILENAME == "diary-export.json"


def test_generate_token_is_url_safe_and_unique():
    first = generate_token()
    second = generate_token()

    assert isinstance(first, str) and first
    assert first != second
    assert len(first) >= 32
    assert set(first) <= set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    )


def test_the_token_store_consumes_a_token_once_then_fails_generically():
    store = ExportTokenStore(ttl_seconds=TOKEN_TTL_SECONDS)
    token = store.issue()

    # The one legitimate consume answers with a bare success outcome — never the
    # burned token, which only the one-time hand-out ever carries.
    assert store.consume(token.value) is True

    with pytest.raises(ExportTokenError):
        store.consume(token.value)  # second use -> generic failure


def test_an_expired_token_fails_with_the_same_generic_failure():
    store = ExportTokenStore(ttl_seconds=0, now=lambda: 0.0)
    token = store.issue()  # expires at t=0
    with pytest.raises(ExportTokenError):
        store.consume(token.value)  # consumed at t=1 -> lapsed


def test_issue_export_token_writes_the_file_private_and_hands_the_token_out_once(tmp_path):
    token = issue_export_token(content="{}", data_dir=tmp_path)

    target = export_token_path(token.value, tmp_path)
    assert target.is_file()
    # The export file name is neutral — no token value in the path — so the
    # bearer credential never lands in a path that exceptions, error messages,
    # directory listings, backups or syncs can echo.
    assert target.name == EXPORT_FILENAME
    assert token.value not in target.name
    assert token.value not in str(target)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert stat.S_IMODE(export_directory(tmp_path).stat().st_mode) == 0o700


def test_a_second_use_of_the_token_fails_and_a_new_export_is_reauthorized(tmp_path):
    store = ExportTokenStore(ttl_seconds=TOKEN_TTL_SECONDS)
    first = issue_export_token(content="{}", data_dir=tmp_path, store=store)

    assert consume_export_token(first.value, store=store) is True
    with pytest.raises(ExportTokenError):
        consume_export_token(first.value, store=store)  # second use -> generic failure

    second = issue_export_token(content="{}", data_dir=tmp_path, store=store)
    assert second.value != first.value
    assert consume_export_token(second.value, store=store) is True


def test_the_token_never_crosses_a_log_line(tmp_path, caplog):
    with caplog.at_level(logging.DEBUG):
        token = issue_export_token(content="{}", data_dir=tmp_path)
        consume_export_token(token.value)

    assert token.value not in caplog.text


def test_the_export_flow_private_file_single_use_and_generic_failure(tmp_path, caplog):
    """Integration: the export lifecycle end to end, through the public flow.

    Drives the export trigger, the private artifact on disk and the first
    consume — the calls a host app makes — rather than the token store in
    isolation, and asserts the privacy contract on the whole path, not just on
    the pieces.
    """
    diary = json.dumps({"2026-12-01": [{"meal": "breakfast", "status": "eaten"}]})
    store = ExportTokenStore(ttl_seconds=TOKEN_TTL_SECONDS)

    hand_out = issue_export_token(content=diary, data_dir=tmp_path, store=store)
    token = hand_out.value

    # (a) the export file exists, and it is private: owner-only directory, owner-only file.
    target = export_token_path(token, tmp_path)
    assert target.is_file()
    # The export file name is neutral — no token value in the path — so the
    # bearer credential never lands in a path that exceptions, error messages,
    # directory listings, backups or syncs can echo.
    assert target.name == EXPORT_FILENAME
    assert token not in target.name
    assert token not in str(target)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert stat.S_IMODE(export_directory(tmp_path).stat().st_mode) == 0o700
    assert json.loads(target.read_text(encoding="utf-8")) == json.loads(diary)

    with caplog.at_level(logging.DEBUG):
        assert consume_export_token(token, store=store) is True  # the one legitimate use
        with pytest.raises(ExportTokenError) as replay:
            consume_export_token(token, store=store)  # second use -> generic failure

    # (d) the token is absent from the logs and from any response after the hand-out.
    assert token not in caplog.text
    assert token not in str(replay.value)

    # (b) the second use of the token fails with the generic failure.
    assert str(replay.value) == GENERIC_TOKEN_FAILURE

    # A new export re-authorizes: a fresh token, a fresh private file, consumptive.
    re_authorized = issue_export_token(content=diary, data_dir=tmp_path, store=store)
    assert consume_export_token(re_authorized.value, store=store) is True


def test_an_expired_export_token_fails_with_the_same_generic_failure(tmp_path):
    store = ExportTokenStore(ttl_seconds=0, now=lambda: 0.0)  # lapsed before the first consume
    token = issue_export_token(content="{}", data_dir=tmp_path, store=store).value

    with pytest.raises(ExportTokenError) as exc:
        consume_export_token(token, store=store)  # consumed after expiry

    # (c) the expired token fails with the same generic failure as a replayed one.
    assert str(exc.value) == GENERIC_TOKEN_FAILURE
