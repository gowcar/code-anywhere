"""Owner-authorized Telegram user client; never accepts a caller-selected peer."""
from __future__ import annotations

import asyncio
import base64
from io import BytesIO
import json
import os
from pathlib import Path
import re
import time


class UserClientError(RuntimeError):
    pass


class TelegramUser:
    def __init__(self, root: Path, owner_id: int, *, factory=None):
        self.root, self.owner_id = Path(root), owner_id
        self.factory = factory
        self.client = None
        self.login_task = None
        self.state = 'not_configured'
        self.error = None
        self.qr_image = None
        self.lock = asyncio.Lock()
        self.last_action = 0.0
        self.bot_id = None
        self.bot_username = None

    def _directory(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root.chmod(0o700)

    def configure(self, api_id, api_hash):
        if self.state in {'connected', 'connecting', 'qr', 'password_required'}:
            raise UserClientError('disconnect_first')
        if type(api_id) is not int or not 0 < api_id < 2 ** 31 or not isinstance(api_hash, str) or not re.fullmatch('[a-fA-F0-9]{32}', api_hash):
            raise UserClientError('invalid_application')
        self._directory()
        target = self.root / 'application.json'
        temporary = target.with_suffix('.tmp')
        with open(os.open(temporary, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600), 'w') as f:
            json.dump({'api_id': api_id, 'api_hash': api_hash}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, target)
        self.state, self.error = 'disconnected', None

    async def _connect(self):
        if self.owner_id <= 0:
            raise UserClientError('private_owner_required')
        self._directory()
        app = json.loads((self.root / 'application.json').read_text())
        factory = self.factory
        if factory is None:
            from telethon import TelegramClient
            factory = TelegramClient
        # Credentials and the user session never enter the Bot Gateway or a model.
        self.client = factory(str(self.root / 'owner'), app['api_id'], app['api_hash'],
            device_model='Code Anywhere read sync', system_version='Linux',
            app_version='1.0', receive_updates=False, flood_sleep_threshold=0,
            connection_retries=3, request_retries=1)
        for path in self.root.glob('owner.session*'):
            path.chmod(0o600)
        await self.client.connect()

    async def _accept(self):
        me = await self.client.get_me()
        if not me or me.id != self.owner_id or getattr(me, 'bot', False):
            await self.client.log_out()
            raise UserClientError('telegram_owner_mismatch')
        self.qr_image, self.state, self.error = None, 'connected', None
        for path in self.root.glob('owner.session*'):
            path.chmod(0o600)

    async def restore(self):
        if not (self.root / 'application.json').exists():
            return
        try:
            await self._connect()
            if await self.client.is_user_authorized():
                await self._accept()
            else:
                self.state = 'disconnected'
        except Exception as exc:
            self.error = str(exc) if isinstance(exc, UserClientError) else 'telegram_connection_failed'
            self.state = 'error'

    async def begin(self):
        async with self.lock:
            if self.state == 'connected' or self.login_task and not self.login_task.done():
                return
            if not (self.root / 'application.json').exists():
                raise UserClientError('application_required')
            if self.client:
                await self.client.disconnect()
            self.state, self.error = 'connecting', None
            self.login_task = asyncio.create_task(self._login(), name='ca:telegram-user-login')

    async def _login(self):
        from telethon.errors import SessionPasswordNeededError
        try:
            await self._connect()
            if await self.client.is_user_authorized():
                return await self._accept()
            qr = await self.client.qr_login()
            for _ in range(12):
                import qrcode
                image = BytesIO()
                qrcode.make(qr.url).save(image, format='PNG')
                self.qr_image = 'data:image/png;base64,' + base64.b64encode(image.getvalue()).decode()
                self.state = 'qr'
                try:
                    await qr.wait(timeout=30)
                    return await self._accept()
                except asyncio.TimeoutError:
                    await qr.recreate()
            self.state, self.error, self.qr_image = 'disconnected', 'login_expired', None
        except SessionPasswordNeededError:
            self.state, self.qr_image = 'password_required', None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.state, self.qr_image = 'error', None
            self.error = str(exc) if isinstance(exc, UserClientError) else 'telegram_login_failed'

    async def password(self, value):
        async with self.lock:
            if self.state != 'password_required' or not isinstance(value, str) or not 1 <= len(value) <= 512:
                raise UserClientError('password_not_requested')
            if time.monotonic() - self.last_action < 3:
                raise UserClientError('try_later')
            self.last_action = time.monotonic()
            try:
                await self.client.sign_in(password=value)
                await self._accept()
            except UserClientError:
                raise
            except Exception:
                raise UserClientError('telegram_password_rejected') from None

    def status(self):
        return {'state': self.state, 'error': self.error, 'qr_image': self.qr_image}

    async def disconnect(self):
        if self.login_task and not self.login_task.done():
            self.login_task.cancel()
            await asyncio.gather(self.login_task, return_exceptions=True)
        if self.client:
            try:
                if await self.client.is_user_authorized():
                    await self.client.log_out()
            finally:
                await self.client.disconnect()
                self.client = None
        self.state, self.error, self.qr_image = 'disconnected', None, None

    async def close(self):
        if self.login_task and not self.login_task.done():
            self.login_task.cancel()
            await asyncio.gather(self.login_task, return_exceptions=True)
        if self.client:
            await self.client.disconnect()

    async def peer(self):
        if self.state != 'connected' or not self.bot_username or not self.bot_id:
            raise UserClientError('telegram_not_connected')
        entity = await self.client.get_entity(self.bot_username)
        if entity.id != self.bot_id or not getattr(entity, 'bot', False):
            raise UserClientError('telegram_bot_identity_mismatch')
        return await self.client.get_input_entity(entity)

    async def history(self):
        """Only this installation's bot, no other chats, and no read side effects."""
        from telethon import functions
        peer = await self.peer()
        response = await self.client(functions.messages.GetForumTopicsRequest(
            peer=peer, offset_date=None, offset_id=0, offset_topic=0, limit=100))
        topics = [t for t in response.topics if hasattr(t, 'read_inbox_max_id')]
        if getattr(response, 'count', len(topics)) > 100:
            raise UserClientError('topic_scan_limit')
        result = {}
        for topic in topics:
            page = await self.client(functions.messages.GetRepliesRequest(peer=peer,
                msg_id=topic.id, offset_id=0, offset_date=None, add_offset=0,
                limit=100, max_id=0, min_id=0, hash=0))
            result[topic.id] = {'read_max': topic.read_inbox_max_id,
                'unread_count': topic.unread_count,
                'messages': [m for m in page.messages
                    if getattr(getattr(m, 'peer_id', None), 'user_id', None) == self.bot_id
                    and not getattr(m, 'out', False)]}
        return result

    async def read_topic(self, topic_id, max_id):
        from telethon import functions
        if type(topic_id) is not int or type(max_id) is not int or min(topic_id, max_id) <= 0:
            raise UserClientError('invalid_read_boundary')
        peer = await self.peer()
        await self.client(functions.messages.ReadDiscussionRequest(peer=peer,
            msg_id=topic_id, read_max_id=max_id))
        result = await self.client(functions.messages.GetForumTopicsByIDRequest(peer=peer, topics=[topic_id]))
        return any(t.id == topic_id and getattr(t, 'read_inbox_max_id', 0) >= max_id
                   for t in result.topics)
