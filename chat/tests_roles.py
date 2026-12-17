from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import User
from .models import Channel
from .test_utils import PresenceTestCase, aclose
from asgi import application
from channels.db import database_sync_to_async

class RoleBadgeTests(PresenceTestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(username='regular_user', password='password')
        self.admin = User.objects.create_superuser(username='admin_user', password='password', email='admin@example.com')
        self.staff = User.objects.create_user(username='staff_user', password='password', is_staff=True)
        self.channel = Channel.objects.create(name='general')

    async def test_role_flags_in_payload(self):
        communicator = WebsocketCommunicator(application, f"ws/chat/{self.channel.id}/")
        
        # Test Admin
        communicator.scope["user"] = self.admin
        connected, _ = await communicator.connect()
        self.assertTrue(connected)
        
        await communicator.send_json_to({
            'command': 'new_message',
            'message': 'I am admin'
        })
        
        while True:
            response = await communicator.receive_json_from()
            if response.get('type') == 'new_message':
                break
        
        self.assertTrue(response.get('is_superuser'))
        self.assertTrue(response.get('is_staff')) # Admins are usually staff too
        
        await aclose(communicator)
        
        # Test Staff
        communicator = WebsocketCommunicator(application, f"ws/chat/{self.channel.id}/")
        communicator.scope["user"] = self.staff
        connected, _ = await communicator.connect()
        self.assertTrue(connected)

        await communicator.send_json_to({
            'command': 'new_message',
            'message': 'I am staff'
        })

        while True:
            response = await communicator.receive_json_from()
            if response.get('type') == 'new_message':
                break
        self.assertFalse(response.get('is_superuser'))
        self.assertTrue(response.get('is_staff'))

        await aclose(communicator)

        # Test Regular
        communicator = WebsocketCommunicator(application, f"ws/chat/{self.channel.id}/")
        communicator.scope["user"] = self.user
        connected, _ = await communicator.connect()
        self.assertTrue(connected)

        await communicator.send_json_to({
            'command': 'new_message',
            'message': 'I am regular'
        })

        while True:
            response = await communicator.receive_json_from()
            if response.get('type') == 'new_message':
                break
        self.assertFalse(response.get('is_superuser'))
        self.assertFalse(response.get('is_staff'))

        await aclose(communicator)
