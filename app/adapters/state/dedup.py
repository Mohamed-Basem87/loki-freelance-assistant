"""Independent dedup ports backed by the existing JSON StateManager."""
from app.ports import DedupStore

class StateDedupStore(DedupStore):
    id = "state-json"
    def __init__(self, state_backend): self._state = state_backend
    async def claim_cross_source_project(self, project_id, job_uuid):
        return await self._state.run(self._state.claim_cross_source_project, project_id, job_uuid)
