"""A wake interval is never a processing deadline."""

import os
import time


def resolve(options, *, capacity=None):
    opts = dict(options)
    profile = opts.get("performance_profile", "balanced")
    if profile not in ("balanced", "conservative", "throughput"):
        raise ValueError("unknown performance profile")
    if profile == "conservative":
        opts.update(
            processors=1,
            parallel_books=1,
            pages_per_chunk=min(4, opts["pages_per_chunk"]),
        )
    if profile == "throughput":
        tested = opts.get("verified_processors", 1)
        if type(tested) != int or tested < 1:
            raise ValueError("invalid measured capacity")
        opts.update(
            processors=min(tested, capacity or os.cpu_count() or 1),
            pages_per_chunk=max(opts["pages_per_chunk"], tested * 2),
        )
    host = opts.get("host_limit_seconds")
    if host is not None and (type(host) != int or host <= opts["reserve_seconds"]):
        raise ValueError("invalid host limit")
    if opts.get("continuous", False) is True:
        opts["max_seconds"] = host
    elif host:
        opts["max_seconds"] = min(host, opts["max_seconds"])
    return opts


def deadline(opts, start=None):
    if opts["max_seconds"] is None:
        return None
    return (
        (time.monotonic() if start is None else start)
        + opts["max_seconds"]
        - opts["reserve_seconds"]
    )
