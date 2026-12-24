"""Work next to requests keeps going when a round fails, and stops with the app."""

import asyncio
import gc

import pytest

from app.jobs import Jobs


async def test_work_runs_without_making_the_caller_wait():
    jobs, done = Jobs(), asyncio.Event()

    async def work():
        await asyncio.sleep(0)
        done.set()

    jobs.soon(work())
    assert not done.is_set()
    await asyncio.wait_for(done.wait(), 5)
    await jobs.close()


async def test_a_failed_round_is_logged_and_the_next_one_still_runs(caplog):
    jobs, rounds, second = Jobs(), 0, asyncio.Event()

    async def work():
        nonlocal rounds
        rounds += 1
        if rounds == 1:
            raise RuntimeError("disk full")
        second.set()

    jobs.every(0.001, work)
    await asyncio.wait_for(second.wait(), 5)
    assert "disk full" in caplog.text
    await jobs.close()


async def test_closing_stops_everything():
    jobs, stopped = Jobs(), False

    async def work():
        nonlocal stopped
        try:
            await asyncio.sleep(60)
        finally:
            stopped = True

    jobs.soon(work())
    await asyncio.sleep(0)
    await jobs.close()
    assert stopped


async def test_what_a_job_begins_while_it_ends_is_ended_as_well():
    jobs = Jobs()

    async def work():
        try:
            await asyncio.sleep(60)
        finally:
            jobs.soon(asyncio.sleep(60))

    jobs.soon(work())
    await asyncio.sleep(0)
    await jobs.close()
    assert asyncio.all_tasks() == {asyncio.current_task()}


@pytest.mark.filterwarnings("error")
async def test_a_job_that_never_got_to_begin_leaves_nothing_behind():
    jobs = Jobs()

    async def work():
        raise AssertionError("it was closed before")

    jobs.soon(work())
    await jobs.close()
    gc.collect()  # Python complains about a coroutine nobody waited for once that is cleared away
