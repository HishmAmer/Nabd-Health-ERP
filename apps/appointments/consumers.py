from channels.generic.websocket import AsyncJsonWebsocketConsumer


class QueueConsumer(AsyncJsonWebsocketConsumer):
    """Public waiting-room screen: read-only stream of called tickets for one branch."""

    async def connect(self):
        self.group = f"queue_{self.scope['url_route']['kwargs']['branch_id']}"
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        await self.channel_layer.group_discard(self.group, self.channel_name)

    async def queue_call(self, event):
        await self.send_json(event["payload"])

    async def queue_update(self, event):
        await self.send_json({"type": "refresh"})
