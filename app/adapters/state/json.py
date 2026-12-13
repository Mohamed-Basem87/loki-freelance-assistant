from app.ports import StateStore


class JsonStateStore(StateStore):
    id = "json"

    def __init__(self, state_backend):
        self._state = state_backend

    def load(self):
        return self._state.load()

    async def get_last_message_id(self, channel_id):
        return await self._state.run(self._state.get_last_message_id, channel_id)

    async def async_set_last_message_id(self, channel_id, message_id):
        return await self._state.async_set_last_message_id(channel_id, message_id)

    async def increment_rtjobs_detail_attempt(self, identity_source, job_id):
        return await self._state.async_increment_rtjobs_detail_attempt(identity_source, job_id)

    async def get_rtjobs_detail_attempt(self, identity_source, job_id):
        return await self._state.async_get_rtjobs_detail_attempt(identity_source, job_id)

    async def clear_rtjobs_detail_attempt(self, identity_source, job_id):
        return await self._state.async_clear_rtjobs_detail_attempt(identity_source, job_id)
