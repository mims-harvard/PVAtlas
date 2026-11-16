"""
Request-coalescing batchers.

This module provides a thread-safe `BlockingBatcher` that coalesces concurrent
work submissions from many worker threads into a single batched compute call
served by a dedicated background thread. It is purposely independent of asyncio
because the retriever runs inside `asyncio.to_thread(...)` worker threads,
not the event loop; the batcher must therefore be safe to call from any thread
and must block the caller until the batched result is ready.

Used to wrap three hot paths:

  1. CrossEncoder.predict(pairs)      — FIX 1
  2. SentenceTransformer.encode([q])  — FIX 2
  3. faiss.Index.search(D, k)         — FIX 4

The three wrappers all share the same coalesce semantics:

  * window: up to `max_wait_ms` milliseconds (default 12ms), or
  * size:   up to `max_batch` items (default 64),
  * whichever fires first.

In single-threaded usage (e.g. smoke test) overhead is one `Event.wait()` and
one batched call of size 1 — within ~1ms — so we never make latency worse.

The implementation favours simplicity over raw throughput. Each in-flight
request gets a `Future`-style object (`_Item`) carrying:

  * `payload` — the work unit to submit
  * `event`   — set when result is ready
  * `result`  — sliced output (or None)
  * `error`   — exception if compute failed

The worker thread:

  * blocks on `queue.get(timeout=max_wait_ms)` to harvest the first item
  * non-blocking drains up to `max_batch-1` more items
  * concatenates payloads with the user-supplied `concat_fn`
  * calls `compute_fn(batch)` exactly once
  * slices results back with `split_fn` and sets each Event

If `compute_fn` raises, the same exception is re-raised on every blocked caller.
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional


@dataclass
class _Item:
    payload: Any
    n: int  # number of result rows this payload should consume
    event: threading.Event = field(default_factory=threading.Event)
    result: Any = None
    error: Optional[BaseException] = None


class BlockingBatcher:
    """Thread-safe batcher with a dedicated worker thread.

    Parameters
    ----------
    name : str
        Identifier (used in log lines).
    compute_fn : Callable[[Any], Any]
        Function called on the concatenated batch. Receives whatever
        `concat_fn` produced; must return an output that `split_fn` can slice.
    concat_fn : Callable[[List[Any]], Any]
        Stack list of payloads into a single batch object (e.g. list of pairs
        for CrossEncoder; numpy 2-D array for FAISS; list[str] for encoder).
    split_fn : Callable[[Any, List[int]], List[Any]]
        Given the compute_fn output and per-item row counts, return per-item
        result slices.
    max_wait_ms : int
        Maximum time the worker will wait to fill the batch.
    max_batch : int
        Maximum number of items per batch.
    """

    def __init__(
        self,
        name: str,
        compute_fn: Callable[[Any], Any],
        concat_fn: Callable[[List[Any]], Any],
        split_fn: Callable[[Any, List[int]], List[Any]],
        max_wait_ms: int = 12,
        max_batch: int = 64,
    ):
        self.name = name
        self._compute_fn = compute_fn
        self._concat_fn = concat_fn
        self._split_fn = split_fn
        # Env override so we can widen the coalescing window without touching call
        # sites. The 12ms default was too short under concurrent load: rerank
        # requests arrived >12ms apart so avg_batch_size stayed ~1 (no GPU batching)
        # and the single-worker cross-encoder (220ms/item) became the bottleneck.
        # A wider window (e.g. 80ms) lets concurrent requests coalesce into one GPU
        # batch → far higher throughput. Set PVATLAS_BATCH_MAX_WAIT_MS to tune.
        import os as _os
        _env_wait = _os.environ.get("PVATLAS_BATCH_MAX_WAIT_MS")
        if _env_wait:
            try:
                max_wait_ms = int(_env_wait)
            except ValueError:
                pass
        self._max_wait = max_wait_ms / 1000.0
        self._max_batch = max_batch
        self._queue: "queue.Queue[_Item]" = queue.Queue()
        self._stop = threading.Event()
        # Metrics (read-only from outside; no lock for cheap inspection)
        self._n_batches = 0
        self._n_items = 0
        self._batch_size_sum = 0
        self._compute_time_sum = 0.0
        self._worker = threading.Thread(
            target=self._run, name=f"BatchedRT[{name}]", daemon=True
        )
        self._worker.start()

    # -------- Public API ------------------------------------------------ #

    def submit(self, payload: Any, n_rows: int = 1, timeout: float = 60.0) -> Any:
        """Submit a payload and BLOCK until its result is ready.

        n_rows: number of rows / scores / vectors this payload contributes.
                E.g. for CrossEncoder pair list of length k, n_rows = k.
        """
        item = _Item(payload=payload, n=n_rows)
        self._queue.put(item)
        if not item.event.wait(timeout=timeout):
            raise TimeoutError(f"BlockingBatcher[{self.name}] timed out after {timeout}s")
        if item.error is not None:
            raise item.error
        return item.result

    def stats(self) -> dict:
        n = max(self._n_batches, 1)
        return {
            "name": self.name,
            "batches": self._n_batches,
            "items": self._n_items,
            "avg_batch_size": self._batch_size_sum / n,
            "avg_compute_ms": (self._compute_time_sum / n) * 1000.0,
        }

    def shutdown(self, timeout: float = 2.0) -> None:
        self._stop.set()
        # Wake worker if it's blocked
        try:
            self._queue.put_nowait(_Item(payload=None, n=0))
        except Exception:
            pass
        self._worker.join(timeout=timeout)

    # -------- Worker ---------------------------------------------------- #

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                first = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if self._stop.is_set() and first.payload is None:
                break

            batch: List[_Item] = [first]
            # Coalesce up to max_batch items within max_wait window
            deadline = time.monotonic() + self._max_wait
            while len(batch) < self._max_batch:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    nxt = self._queue.get(timeout=remaining)
                except queue.Empty:
                    break
                if self._stop.is_set() and nxt.payload is None:
                    # Drain stop sentinel; finalise current batch first.
                    break
                batch.append(nxt)

            # Run batched compute
            try:
                concat = self._concat_fn([it.payload for it in batch])
                t0 = time.perf_counter()
                out = self._compute_fn(concat)
                elapsed = time.perf_counter() - t0
                self._compute_time_sum += elapsed
                row_counts = [it.n for it in batch]
                slices = self._split_fn(out, row_counts)
                if len(slices) != len(batch):
                    raise RuntimeError(
                        f"BlockingBatcher[{self.name}]: split_fn returned {len(slices)} "
                        f"slices but batch had {len(batch)} items"
                    )
                for it, sl in zip(batch, slices):
                    it.result = sl
                    it.event.set()
            except BaseException as e:
                for it in batch:
                    it.error = e
                    it.event.set()

            self._n_batches += 1
            self._n_items += len(batch)
            self._batch_size_sum += len(batch)


# ----------------------------------------------------------------------- #
# Convenience builders for the three batchers the server uses.            #
# Each builder is a thin closure over the underlying model handle.        #
# ----------------------------------------------------------------------- #


def build_rerank_batcher(cross_encoder, max_wait_ms: int = 12, max_batch: int = 64) -> BlockingBatcher:
    """Batcher around CrossEncoder.predict(pairs).

    Each `submit(pairs, n_rows=len(pairs))` returns the rerank scores for that
    pair list. Internally we flatten pair-lists across items and slice the
    output by row counts.
    """
    def _concat(payloads: List[List[tuple]]) -> List[tuple]:
        out: List[tuple] = []
        for p in payloads:
            out.extend(p)
        return out

    def _compute(all_pairs: List[tuple]) -> Any:
        if not all_pairs:
            return []
        # CrossEncoder accepts a list of (q, d) tuples; we let it pick its own
        # internal batch_size (the inner Transformer minibatch). What we batch
        # here is *requests*, not minibatches.
        scores = cross_encoder.predict(all_pairs)
        if hasattr(scores, "tolist"):
            scores = scores.tolist()
        return list(scores)

    def _split(out: List[float], row_counts: List[int]) -> List[List[float]]:
        slices: List[List[float]] = []
        i = 0
        for n in row_counts:
            slices.append(out[i:i + n])
            i += n
        return slices

    return BlockingBatcher(
        name="rerank",
        compute_fn=_compute,
        concat_fn=_concat,
        split_fn=_split,
        max_wait_ms=max_wait_ms,
        max_batch=max_batch,
    )


def build_query_encoder_batcher(embedding_model, max_wait_ms: int = 10, max_batch: int = 64) -> BlockingBatcher:
    """Batcher around SentenceTransformer.encode([...]).

    Each `submit(query_str, n_rows=1)` returns a single 768-d float32 vector.
    """
    import numpy as np

    def _concat(payloads: List[str]) -> List[str]:
        return list(payloads)

    def _compute(queries: List[str]) -> Any:
        if not queries:
            return np.empty((0, 0), dtype=np.float32)
        embs = embedding_model.encode(queries, convert_to_numpy=True, show_progress_bar=False)
        return np.asarray(embs, dtype=np.float32)

    def _split(embs: Any, row_counts: List[int]) -> List[Any]:
        # Each row_count is always 1 for the query-encoder batcher.
        slices: List[Any] = []
        i = 0
        for n in row_counts:
            if n == 1:
                slices.append(embs[i])
            else:
                slices.append(embs[i:i + n])
            i += n
        return slices

    return BlockingBatcher(
        name="query_encoder",
        compute_fn=_compute,
        concat_fn=_concat,
        split_fn=_split,
        max_wait_ms=max_wait_ms,
        max_batch=max_batch,
    )


def build_faiss_batcher(faiss_index, default_k: int, max_wait_ms: int = 10, max_batch: int = 32) -> BlockingBatcher:
    """Batcher around faiss.Index.search(D, k).

    Each submit payload is `(q_emb_1d, k)`. We stack q_emb vectors and pick the
    largest k in the batch; per-item slices are clipped to that item's k.
    """
    import numpy as np

    def _concat(payloads):
        # payloads: List[Tuple[np.ndarray (d,), int]]
        if not payloads:
            return None
        vecs = [np.ascontiguousarray(p[0], dtype=np.float32).reshape(1, -1) for p in payloads]
        ks = [int(p[1]) for p in payloads]
        D = np.concatenate(vecs, axis=0) if len(vecs) > 1 else vecs[0]
        return (D, ks)

    def _compute(packed):
        if packed is None:
            return None
        D, ks = packed
        k_max = max(ks) if ks else 1
        # Bound by ntotal
        try:
            k_max = min(k_max, int(faiss_index.ntotal))
        except Exception:
            pass
        if k_max <= 0:
            k_max = 1
        scores, indices = faiss_index.search(D, k_max)
        return (scores, indices, ks)

    def _split(out, row_counts):
        # Each row_count is always 1 for FAISS (one query per submit).
        if out is None:
            return [None] * len(row_counts)
        scores, indices, ks = out
        slices = []
        for i, n in enumerate(row_counts):
            assert n == 1, "faiss batcher expects n_rows=1 per submission"
            k_i = ks[i]
            sc = scores[i:i + 1, :k_i]
            ix = indices[i:i + 1, :k_i]
            slices.append((sc, ix))
        return slices

    return BlockingBatcher(
        name="faiss",
        compute_fn=_compute,
        concat_fn=_concat,
        split_fn=_split,
        max_wait_ms=max_wait_ms,
        max_batch=max_batch,
    )
