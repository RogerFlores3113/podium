"""A model that plays back a script, for tests of everything around the model."""

import asyncio
import copy

from app.providers.base import Done, ModelInfo, TextDelta


class ScriptedAdapter:
    """Each script answers one request. Besides events it can hold exceptions to raise, seconds to wait,
    asyncio.Events to wait for, and functions to call."""

    def __init__(self):
        self.scripts: list[tuple] = []
        self.requests: list = []
        self.closed = 0  # streams that ended early, because Podium stopped listening

    def will(self, *script) -> None:
        self.scripts.append(script)

    async def stream(self, _http, _target, request):
        self.requests.append(copy.deepcopy(request))
        script = self.scripts.pop(0) if self.scripts else (TextDelta("ok"), Done("stop"))
        finished = False
        try:
            for item in script:
                if isinstance(item, BaseException):
                    raise item
                if isinstance(item, int | float):
                    await asyncio.sleep(item)
                elif isinstance(item, asyncio.Event):
                    await item.wait()
                elif callable(item):
                    item()
                else:
                    yield item
            finished = True
        finally:
            self.closed += not finished

    async def models(self, _http, _target):
        return [ModelInfo(id="small", name="Small")]

    async def embed(self, _http, _target, _model, texts):
        return [[float(len(text)), 1.0] for text in texts]
