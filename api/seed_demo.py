"""Load the five recorded demo incidents (real agent runs on benchmark data) into the store.

python -m api.seed_demo            # uses POSTGRES_* env, like the API
docker compose exec api python -m api.seed_demo
"""

from __future__ import annotations

from pathlib import Path

from agents.pg import postgres_dsn
from agents.state import IncidentState
from api.models import AuditEvent, IncidentRow, now
from api.store import IncidentStore, build_store

DATA = Path(__file__).parent / "demo_data"


def seed(store: IncidentStore) -> list[str]:
    t, ids = now(), []
    for i, path in enumerate(sorted(DATA.glob("*.json"))):
        state = IncidentState.model_validate_json(path.read_text(encoding="utf-8"))
        store.save(
            IncidentRow(
                id=state.alert.id,
                run_status="done",
                state=state,
                created_at=t - 600 * i - 60,
                updated_at=t - 600 * i,
                audit=[
                    AuditEvent(
                        actor="autosre",
                        action="replayed benchmark incident (real agent run on recorded data)",
                    )
                ],
            )
        )
        ids.append(state.alert.id)
    return ids


if __name__ == "__main__":
    store = build_store(postgres_dsn())
    print(f"store: {type(store).__name__}")
    for incident_id in seed(store):
        print("seeded", incident_id)
