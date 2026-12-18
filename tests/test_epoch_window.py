"""Deterministic tests for subnet epoch and commit-reveal window arithmetic."""

import pytest

from subnet_contracts.epoch_window import (
    blocks_until_commit_reveal_close,
    compute_subnet_epoch,
)

# --- compute_subnet_epoch -------------------------------------------------


def test_genesis_block_full_result():
    assert compute_subnet_epoch(0, netuid=1, tempo=360) == {
        "block": 0,
        "netuid": 1,
        "tempo": 360,
        "epoch_index": 0,
        "epoch_start_block": 0,
        "epoch_end_block": 358,
        "block_in_epoch": 2,
        "blocks_until_next_epoch": 358,
        "is_epoch_block": False,
    }


def test_epoch_block_is_last_block_of_its_epoch():
    result = compute_subnet_epoch(358, netuid=1, tempo=360)

    assert result["epoch_index"] == 0
    assert result["block_in_epoch"] == 360
    assert result["blocks_until_next_epoch"] == 0
    assert result["epoch_end_block"] == 358
    assert result["is_epoch_block"] is True


def test_block_after_epoch_starts_next_epoch():
    assert compute_subnet_epoch(359, netuid=1, tempo=360) == {
        "block": 359,
        "netuid": 1,
        "tempo": 360,
        "epoch_index": 1,
        "epoch_start_block": 359,
        "epoch_end_block": 719,
        "block_in_epoch": 0,
        "blocks_until_next_epoch": 360,
        "is_epoch_block": False,
    }


def test_key_order_is_stable():
    assert list(compute_subnet_epoch(5, netuid=0, tempo=10)) == [
        "block",
        "netuid",
        "tempo",
        "epoch_index",
        "epoch_start_block",
        "epoch_end_block",
        "block_in_epoch",
        "blocks_until_next_epoch",
        "is_epoch_block",
    ]


def test_netuid_staggers_epoch_blocks():
    epoch_blocks = {
        netuid: [
            b for b in range(30) if compute_subnet_epoch(b, netuid=netuid, tempo=9)["is_epoch_block"]
        ]
        for netuid in (0, 1, 2)
    }

    assert epoch_blocks == {0: [8, 18, 28], 1: [7, 17, 27], 2: [6, 16, 26]}


def test_epoch_blocks_are_spaced_by_tempo_plus_one():
    epoch_blocks = [
        b for b in range(2000) if compute_subnet_epoch(b, netuid=18, tempo=99)["is_epoch_block"]
    ]

    assert len(epoch_blocks) == 20
    assert all(later - earlier == 100 for earlier, later in zip(epoch_blocks, epoch_blocks[1:]))


def test_invariants_hold_across_range():
    for netuid in (0, 3, 64):
        for block in range(0, 500):
            result = compute_subnet_epoch(block, netuid=netuid, tempo=12)
            assert 0 <= result["block_in_epoch"] <= 12
            assert result["block_in_epoch"] + result["blocks_until_next_epoch"] == 12
            assert result["epoch_start_block"] <= block <= result["epoch_end_block"]
            assert result["epoch_end_block"] == block + result["blocks_until_next_epoch"]
            if result["epoch_start_block"] > 0:
                assert result["epoch_end_block"] - result["epoch_start_block"] == 12


def test_epoch_zero_start_is_clamped_to_genesis():
    result = compute_subnet_epoch(0, netuid=50, tempo=100)

    assert result["epoch_index"] == 0
    assert result["epoch_start_block"] == 0
    assert result["block_in_epoch"] == 51
    assert result["epoch_end_block"] == 49


def test_large_netuid_can_start_beyond_epoch_zero():
    result = compute_subnet_epoch(0, netuid=65535, tempo=1)

    assert result["epoch_index"] == 32768
    assert result["block_in_epoch"] == 0
    assert result["epoch_start_block"] == 0
    assert result["epoch_end_block"] == 1


def test_tempo_one_alternates_epoch_blocks():
    flags = [compute_subnet_epoch(b, netuid=0, tempo=1)["is_epoch_block"] for b in range(6)]

    assert flags == [True, False, True, False, True, False]


def test_large_block_number():
    block = 10**12
    result = compute_subnet_epoch(block, netuid=7, tempo=360)

    assert result["epoch_index"] == (block + 8) // 361
    assert result["block_in_epoch"] == (block + 8) % 361


def test_repeated_calls_are_identical():
    first = compute_subnet_epoch(4321, netuid=3, tempo=99)
    second = compute_subnet_epoch(4321, netuid=3, tempo=99)

    assert first == second
    assert first is not second


# --- blocks_until_commit_reveal_close -------------------------------------


def test_commit_reveal_default_full_result():
    assert blocks_until_commit_reveal_close(100, netuid=1, tempo=360) == {
        "block": 100,
        "netuid": 1,
        "tempo": 360,
        "reveal_epochs": 1,
        "commit_epoch": 0,
        "reveal_epoch": 1,
        "reveal_open_block": 359,
        "reveal_close_block": 719,
        "blocks_until_reveal_open": 259,
        "blocks_until_close": 619,
    }


def test_commit_reveal_multiple_epochs():
    result = blocks_until_commit_reveal_close(100, netuid=1, tempo=360, reveal_epochs=3)

    assert result["commit_epoch"] == 0
    assert result["reveal_epoch"] == 3
    assert result["reveal_open_block"] == 1081
    assert result["reveal_close_block"] == 1441
    assert result["blocks_until_reveal_open"] == 981
    assert result["blocks_until_close"] == 1341


def test_commit_on_epoch_block_reveals_in_following_epoch():
    result = blocks_until_commit_reveal_close(358, netuid=1, tempo=360)

    assert result["commit_epoch"] == 0
    assert result["reveal_open_block"] == 359
    assert result["blocks_until_reveal_open"] == 1
    assert result["blocks_until_close"] == 361


def test_commit_on_first_block_of_epoch():
    result = blocks_until_commit_reveal_close(359, netuid=1, tempo=360)

    assert result["commit_epoch"] == 1
    assert result["reveal_open_block"] == 720
    assert result["reveal_close_block"] == 1080
    assert result["blocks_until_reveal_open"] == 361
    assert result["blocks_until_close"] == 721


def test_reveal_window_matches_compute_subnet_epoch():
    for block in range(0, 300, 7):
        window = blocks_until_commit_reveal_close(block, netuid=4, tempo=20, reveal_epochs=2)
        opened = compute_subnet_epoch(window["reveal_open_block"], netuid=4, tempo=20)
        closed = compute_subnet_epoch(window["reveal_close_block"], netuid=4, tempo=20)
        after = compute_subnet_epoch(window["reveal_close_block"] + 1, netuid=4, tempo=20)

        assert window["commit_epoch"] == compute_subnet_epoch(block, netuid=4, tempo=20)["epoch_index"]
        assert opened["epoch_index"] == window["reveal_epoch"]
        assert opened["block_in_epoch"] == 0
        assert closed["epoch_index"] == window["reveal_epoch"]
        assert closed["is_epoch_block"] is True
        assert after["epoch_index"] == window["reveal_epoch"] + 1
        assert window["blocks_until_reveal_open"] > 0
        assert window["reveal_close_block"] - window["reveal_open_block"] == 20


def test_commit_reveal_key_order_is_stable():
    assert list(blocks_until_commit_reveal_close(0, netuid=0, tempo=10)) == [
        "block",
        "netuid",
        "tempo",
        "reveal_epochs",
        "commit_epoch",
        "reveal_epoch",
        "reveal_open_block",
        "reveal_close_block",
        "blocks_until_reveal_open",
        "blocks_until_close",
    ]


# --- validation -----------------------------------------------------------


@pytest.mark.parametrize("func", [compute_subnet_epoch, blocks_until_commit_reveal_close])
@pytest.mark.parametrize(
    "block, netuid, tempo, error",
    [
        (-1, 1, 360, ValueError),
        (0, -1, 360, ValueError),
        (0, 65536, 360, ValueError),
        (0, 1, 0, ValueError),
        (0, 1, 65536, ValueError),
        (1.0, 1, 360, TypeError),
        ("1", 1, 360, TypeError),
        (True, 1, 360, TypeError),
        (0, None, 360, TypeError),
        (0, 1, False, TypeError),
    ],
)
def test_invalid_common_arguments(func, block, netuid, tempo, error):
    with pytest.raises(error):
        func(block, netuid=netuid, tempo=tempo)


@pytest.mark.parametrize("reveal_epochs, error", [(0, ValueError), (-2, ValueError), (1.5, TypeError), (True, TypeError)])
def test_invalid_reveal_epochs(reveal_epochs, error):
    with pytest.raises(error, match="reveal_epochs"):
        blocks_until_commit_reveal_close(0, netuid=1, tempo=360, reveal_epochs=reveal_epochs)


def test_netuid_and_tempo_are_keyword_only():
    with pytest.raises(TypeError):
        compute_subnet_epoch(0, 1, 360)
    with pytest.raises(TypeError):
        blocks_until_commit_reveal_close(0, 1, 360)


def test_boundary_values_accepted():
    result = compute_subnet_epoch(0, netuid=65535, tempo=65535)

    assert result["epoch_index"] == 1
    assert result["block_in_epoch"] == 0
