"""Deterministic Bittensor subnet epoch and commit-reveal window arithmetic.

The two public entry points mirror the block arithmetic used by subtensor:

* :func:`compute_subnet_epoch` locates a block inside its subnet epoch.
* :func:`blocks_until_commit_reveal_close` computes the reveal window for a
  weight commit made at a given block.

Both are pure functions of their arguments: no chain state or wall clock is
read, and equal inputs always produce equal dictionaries.

Epoch arithmetic
----------------
Subnets are staggered by ``netuid`` so they do not all run their epoch on the
same block.  With ``period = tempo + 1`` and ``offset = netuid + 1``:

* ``epoch_index = (block + offset) // period``;
* ``block_in_epoch = (block + offset) % period`` (``0`` .. ``tempo``);
* ``blocks_until_next_epoch = tempo - block_in_epoch``.

The epoch (weight consensus) runs on the block where
``blocks_until_next_epoch == 0``; that block is the last block of its epoch
index, and the next block starts ``epoch_index + 1``.

``epoch_start_block`` is ``epoch_index * period - offset`` clamped to ``0``,
because epoch ``0`` begins before genesis for every subnet.
``epoch_end_block`` is ``block + blocks_until_next_epoch`` (inclusive).

Commit-reveal arithmetic
------------------------
A commit made at ``block`` belongs to ``commit_epoch = epoch_index(block)``
and may only be revealed during ``reveal_epoch = commit_epoch +
reveal_epochs``.  The reveal window spans that whole epoch, both ends
inclusive; the commit expires after ``reveal_close_block``.

Validation
----------
All arguments must be ``int`` (``bool`` is rejected) or :class:`TypeError` is
raised.  Range violations raise :class:`ValueError`:

* ``block >= 0``;
* ``0 <= netuid <= 65535`` (subtensor ``u16``);
* ``1 <= tempo <= 65535`` (a zero tempo never runs an epoch);
* ``reveal_epochs >= 1``.

The implementation uses only the Python standard library.
"""

from __future__ import annotations

from typing import Any

__all__ = ["blocks_until_commit_reveal_close", "compute_subnet_epoch"]

_U16_MAX = 65535


def _validate_int(value: Any, field: str, minimum: int, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field}: must be an integer")
    if value < minimum:
        raise ValueError(f"{field}: must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field}: must be <= {maximum}")
    return value


def _validate_common(block: Any, netuid: Any, tempo: Any) -> tuple[int, int, int]:
    return (
        _validate_int(block, "block", 0),
        _validate_int(netuid, "netuid", 0, _U16_MAX),
        _validate_int(tempo, "tempo", 1, _U16_MAX),
    )


def _epoch_start_block(epoch_index: int, netuid: int, tempo: int) -> int:
    return max(0, epoch_index * (tempo + 1) - (netuid + 1))


def compute_subnet_epoch(block: int, *, netuid: int, tempo: int) -> dict:
    """Return the position of ``block`` within its subnet epoch.

    The returned dict has exactly these keys, in insertion order:
    ``block``, ``netuid``, ``tempo``, ``epoch_index``, ``epoch_start_block``,
    ``epoch_end_block``, ``block_in_epoch``, ``blocks_until_next_epoch``,
    ``is_epoch_block``.  See the module docstring for the arithmetic.
    """

    block, netuid, tempo = _validate_common(block, netuid, tempo)

    epoch_index, block_in_epoch = divmod(block + netuid + 1, tempo + 1)
    blocks_until_next_epoch = tempo - block_in_epoch

    return {
        "block": block,
        "netuid": netuid,
        "tempo": tempo,
        "epoch_index": epoch_index,
        "epoch_start_block": _epoch_start_block(epoch_index, netuid, tempo),
        "epoch_end_block": block + blocks_until_next_epoch,
        "block_in_epoch": block_in_epoch,
        "blocks_until_next_epoch": blocks_until_next_epoch,
        "is_epoch_block": blocks_until_next_epoch == 0,
    }


def blocks_until_commit_reveal_close(
    block: int, *, netuid: int, tempo: int, reveal_epochs: int = 1
) -> dict:
    """Return the reveal window for a commit made at ``block``.

    The returned dict has exactly these keys, in insertion order:
    ``block``, ``netuid``, ``tempo``, ``reveal_epochs``, ``commit_epoch``,
    ``reveal_epoch``, ``reveal_open_block``, ``reveal_close_block``,
    ``blocks_until_reveal_open``, ``blocks_until_close``.  Block counts are
    measured from ``block``; see the module docstring for the arithmetic.
    """

    block, netuid, tempo = _validate_common(block, netuid, tempo)
    reveal_epochs = _validate_int(reveal_epochs, "reveal_epochs", 1)

    commit_epoch = (block + netuid + 1) // (tempo + 1)
    reveal_epoch = commit_epoch + reveal_epochs
    reveal_open_block = _epoch_start_block(reveal_epoch, netuid, tempo)
    reveal_close_block = _epoch_start_block(reveal_epoch + 1, netuid, tempo) - 1

    return {
        "block": block,
        "netuid": netuid,
        "tempo": tempo,
        "reveal_epochs": reveal_epochs,
        "commit_epoch": commit_epoch,
        "reveal_epoch": reveal_epoch,
        "reveal_open_block": reveal_open_block,
        "reveal_close_block": reveal_close_block,
        "blocks_until_reveal_open": reveal_open_block - block,
        "blocks_until_close": reveal_close_block - block,
    }
