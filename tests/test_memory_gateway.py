"""MemoryGateway contracts, checked against a stand-in for Cognee (no network, no store).

Run from the repo root:  ~/deskrelay-venv/bin/python -m unittest discover -s tests
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

# The real cognee package is imported for its exception types and prompt template.
# Point its storage at a scratch directory so nothing can land anywhere else.
_SCRATCH = tempfile.mkdtemp(prefix="deskrelay-tests-")
for _name in ("SYSTEM_ROOT_DIRECTORY", "DATA_ROOT_DIRECTORY", "CACHE_ROOT_DIRECTORY"):
    os.environ[_name] = str(Path(_SCRATCH) / _name.lower())
os.environ.setdefault("LOG_LEVEL", "ERROR")
os.environ.setdefault("TELEMETRY_DISABLED", "1")

from cognee import SearchType  # noqa: E402
from cognee.infrastructure.llm.prompts import render_prompt  # noqa: E402
from cognee.modules.retrieval.exceptions.exceptions import NoDataError  # noqa: E402

from deskrelay import memory  # noqa: E402
from deskrelay.config import Settings  # noqa: E402
from deskrelay.memory import EMPTY, FOUND, MISSING, MemoryGateway, MemoryOffline  # noqa: E402

SETTINGS = Settings(
    llm_provider="test",
    llm_model="test-model",
    embedding_provider="test",
    embedding_model="test-embedding",
    embedding_dimensions=8,
    data_dir=Path(_SCRATCH),
    llm_api_key="not-a-real-key-000",
    embedding_api_key="not-a-real-key-000",
)


def graph_entry(query: str, context: str, data_id: str) -> SimpleNamespace:
    """A recall entry shaped like Cognee's only_context graph result."""
    prompt = render_prompt(memory._GRAPH_PROMPT_TEMPLATE, {"question": query, "context": context})
    evidence = [{"kind": "segment", "data_id": data_id, "document_name": f"doc-{data_id}"}]
    return SimpleNamespace(source="graph", text=prompt, metadata={"evidence": evidence})


class FakeCognee:
    """Records calls; ``gate`` lets a test hold a write open."""

    SearchType = SearchType

    def __init__(self, datasets: dict[str, str]) -> None:
        self.gate = asyncio.Event()
        self.gate.set()
        self.active: dict[str, int] = {}
        self.overlaps: list[str] = []
        self.recall_calls: list[tuple[tuple, dict]] = []
        self.remember_calls: list[tuple[tuple, dict]] = []
        self.recall_error: Exception | None = None
        self.unbuilt: set[str] = set()
        self.ids = datasets
        rows = [SimpleNamespace(name=name, id=dataset_id) for name, dataset_id in datasets.items()]
        self.datasets = SimpleNamespace(list_datasets=self._list(rows), list_data=self._list_data)

    @staticmethod
    def _list(rows: list) -> object:
        async def list_datasets() -> list:
            return rows

        return list_datasets

    @staticmethod
    async def _list_data(dataset_id: str) -> list:
        return [
            SimpleNamespace(
                id=f"data-{dataset_id}", external_metadata={"source_id": f"src-{dataset_id}"}
            )
        ]

    async def _enter(self, names: list[str]) -> None:
        for name in names:
            if self.active.get(name):
                self.overlaps.append(name)
            self.active[name] = self.active.get(name, 0) + 1

    def _leave(self, names: list[str]) -> None:
        for name in names:
            self.active[name] -= 1

    async def recall(self, *args, **kwargs) -> list:
        self.recall_calls.append((args, kwargs))
        (name,) = kwargs["datasets"]
        await self._enter([name])
        try:
            await asyncio.sleep(0)
            if self.recall_error is not None:
                raise self.recall_error
            if name in self.unbuilt:
                raise NoDataError(message=f"Dataset '{name}' has no graph.")
            return [graph_entry(args[0], f"context of {name}", f"data-{self.ids[name]}")]
        finally:
            self._leave([name])

    async def remember(self, *args, **kwargs) -> SimpleNamespace:
        self.remember_calls.append((args, kwargs))
        name = kwargs["dataset_name"]
        await self._enter([name])
        try:
            await self.gate.wait()
            return SimpleNamespace(status="completed", items=[{"id": "new-data-id"}])
        finally:
            self._leave([name])

    async def cognify(self, datasets: list[str]) -> dict:
        await self._enter(datasets)
        try:
            await asyncio.sleep(0.01)
            return {name: SimpleNamespace(dataset_name=name, status="done") for name in datasets}
        finally:
            self._leave(datasets)


class MemoryGatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._saved = (memory._cognee, memory._ready, memory._locks)
        self.fake = FakeCognee(
            {
                "northstar_brain": "n1",
                "meridian_brain": "m1",
                "public_filings": "p1",
                "staged": "s1",
            }
        )
        memory._cognee, memory._ready, memory._locks = self.fake, True, None
        self.gateway = MemoryGateway(settings=SETTINGS)

    def tearDown(self) -> None:
        memory._cognee, memory._ready, memory._locks = self._saved

    async def test_another_dataset_does_not_wait_behind_a_slow_write(self) -> None:
        self.fake.gate.clear()  # the northstar write stays in flight
        write = asyncio.create_task(self.gateway.remember("a note", "northstar_brain", "note-1"))
        await asyncio.sleep(0.01)

        other = await asyncio.wait_for(self.gateway.recall("q", "meridian_brain"), timeout=1)
        self.assertEqual(other.contexts[0].status, FOUND)

        same = asyncio.create_task(self.gateway.recall("q", "northstar_brain"))
        await asyncio.sleep(0.05)
        self.assertFalse(same.done(), "a recall on the dataset being written must wait")

        self.fake.gate.set()
        receipt = await asyncio.wait_for(write, timeout=1)
        self.assertEqual((receipt.status, receipt.data_ids), ("completed", ["new-data-id"]))
        self.assertEqual((await asyncio.wait_for(same, timeout=1)).contexts[0].status, FOUND)
        self.assertEqual(self.fake.overlaps, [], "two calls ran on one dataset at once")

    async def test_multi_dataset_calls_lock_in_sorted_order_and_do_not_deadlock(self) -> None:
        taken: dict[str, list[str]] = {}  # per calling task, the locks in the order it took them
        real_lock = memory._dataset_lock

        def recording_lock(name: str) -> asyncio.Lock:
            taken.setdefault(asyncio.current_task().get_name(), []).append(name)
            return real_lock(name)

        memory._dataset_lock = recording_lock
        try:
            await asyncio.wait_for(
                asyncio.gather(
                    self.gateway.cognify(["public_filings", "meridian_brain"]),
                    self.gateway.cognify(["meridian_brain", "public_filings"]),
                    self.gateway.cognify(["northstar_brain"]),
                ),
                timeout=2,
            )
        finally:
            memory._dataset_lock = real_lock
        self.assertEqual(
            sorted(taken.values()),
            [
                ["meridian_brain", "public_filings"],
                ["meridian_brain", "public_filings"],
                ["northstar_brain"],
            ],
        )
        self.assertEqual(self.fake.overlaps, [], "overlapping cognify calls ran at once")

    async def test_recall_pins_the_cognee_call(self) -> None:
        await self.gateway.recall("what is capex?", ["public_filings"])
        ((args, kwargs),) = self.fake.recall_calls
        self.assertEqual(args, ("what is capex?", SearchType.GRAPH_COMPLETION))
        self.assertEqual(kwargs["datasets"], ["public_filings"])
        self.assertIs(kwargs["only_context"], True)
        self.assertNotIn("session_id", kwargs)

    async def test_missing_or_empty_dataset_is_an_empty_result_not_a_failure(self) -> None:
        self.fake.unbuilt.add("staged")
        result = await self.gateway.recall("q", ["public_filings", "no_such_dataset", "staged"])

        self.assertEqual([item.status for item in result.contexts], [FOUND, MISSING, EMPTY])
        self.assertEqual(result.contexts[0].context, "context of public_filings")
        self.assertEqual(result.context, "[public_filings]\ncontext of public_filings")
        self.assertEqual([source.source_id for source in result.sources], ["src-p1"])
        # The unknown name never reached Cognee, which would have raised on it.
        self.assertEqual(
            [kwargs["datasets"] for _, kwargs in self.fake.recall_calls],
            [["public_filings"], ["staged"]],
        )

        nothing = await self.gateway.recall("q", ["no_such_dataset"])
        self.assertEqual((nothing.context, nothing.contexts[0].status), ("", MISSING))

    async def test_a_cognee_failure_raises_memory_offline(self) -> None:
        self.fake.recall_error = RuntimeError("vector store unreachable")
        with self.assertRaises(MemoryOffline) as raised:
            await self.gateway.recall("q", ["public_filings", "no_such_dataset"])
        self.assertIn("vector store unreachable", str(raised.exception))

    async def test_live_writes_skip_self_improvement_and_sessions(self) -> None:
        await self.gateway.remember(
            "The Form 10-K capex total includes the first quarter.", "northstar_brain", "c-1"
        )
        ((args, kwargs),) = self.fake.remember_calls
        self.assertEqual(kwargs, {"dataset_name": "northstar_brain", "self_improvement": False})
        self.assertTrue(args[0].literal_text)
        self.assertEqual(args[0].external_metadata, {"source_id": "c-1"})


if __name__ == "__main__":
    unittest.main()
