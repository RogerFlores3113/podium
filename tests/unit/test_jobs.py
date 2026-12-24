"""Work next to requests keeps going when a round fails, and stops with the app."""

import asyncio

from app.jobs import Jobs


async def test_work_runs_without_making_the_caller_wait():
    jobs, done = Jobs(), asyncio.Event()

    async def work():
        await asyncio.sleep(0)
        done.set()

    jobs.soon(work())
    assert not done.is_set()
    await asyncio.wait_for(done.wait(), 1)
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
    await asyncio.wait_for(second.wait(), 1)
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
