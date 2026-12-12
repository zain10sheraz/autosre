import re

from api.seed_demo import DATA, seed
from api.store import InMemoryIncidentStore


def test_demo_incidents_load_with_clean_postmortems() -> None:
    store = InMemoryIncidentStore()
    ids = seed(store)
    assert len(ids) == len(list(DATA.glob("*.json"))) == 5
    assert all(i.startswith("demo-") for i in ids)
    for i in ids:
        row = store.get(i)
        assert row is not None and row.state is not None and row.state.postmortem
        pm = row.state.postmortem
        assert "alert fired:" not in pm  # recorded alerts must not show a live clock
        ttd = float(re.search(r"Time to diagnosis:\*\* ([\d.]+)s", pm).group(1))  # type: ignore[union-attr]
        assert 0 < ttd < 600  # minutes, not the 375144 s the replayed clock used to give
