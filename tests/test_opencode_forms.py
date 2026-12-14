import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from src.opencode.forms import Forms
from src.opencode.client import OpenCodeError


class FormTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bridge = SimpleNamespace(client=SimpleNamespace(request=AsyncMock()), send=AsyncMock(), pending_forms=AsyncMock())
        self.forms = Forms(self.bridge)
        self.thread = {"session_id": "ses_test", "chat_id": 42, "topic_id": 7}

    def button(self, row=0):
        data = self.bridge.send.call_args.kwargs["reply_markup"].inline_keyboard[row][0].callback_data
        _, token, value = data.split(":")
        return token, value

    async def test_multi_question_and_multiselect_submit_one_structured_answer(self):
        form = {"id": "form_a", "title": "Choose", "fields": [
            {"key": "color", "type": "string", "options": [{"value": "blue", "label": "Blue"}], "required": True},
            {"key": "features", "type": "multiselect", "options": [{"value": "a", "label": "A"}, {"value": "b", "label": "B"}]},
        ]}
        await self.forms.offer(self.thread, form)
        await self.forms.callback(self.thread, *self.button())
        await self.forms.callback(self.thread, *self.button())
        await self.forms.callback(self.thread, *self.button(1))
        token, _ = self.button()
        await self.forms.callback(self.thread, token, "done")
        self.bridge.client.request.assert_awaited_once_with("POST", "/api/session/ses_test/form/form_a/reply",
                                                           body={"answer": {"color": "blue", "features": ["a", "b"]}})

    async def test_stale_button_cannot_answer_the_next_question(self):
        await self.forms.offer(self.thread, {"id": "form_a", "title": "Choose", "fields": [
            {"key": "a", "type": "boolean"}, {"key": "b", "type": "boolean"}]})
        old = self.button()
        await self.forms.callback(self.thread, *old)
        await self.forms.callback(self.thread, *old)
        self.bridge.client.request.assert_not_awaited()
        self.assertEqual(self.forms.dialogs[(42, 7)]["answer"], {"a": True})

    async def test_backend_validation_failure_keeps_form_answerable(self):
        self.bridge.client.request.side_effect = OpenCodeError(400, "invalid answer")
        await self.forms.offer(self.thread, {"id": "form_a", "title": "Number", "fields": [{"key": "n", "type": "integer"}]})
        self.assertTrue(await self.forms.text(self.thread, "7"))
        self.assertEqual(self.forms.dialogs[(42, 7)]["index"], 0)

    async def test_plain_text_answers_are_typed_and_conditionals_are_respected(self):
        await self.forms.offer(self.thread, {"id": "form_a", "title": "Number", "fields": [
            {"key": "n", "type": "integer"}, {"key": "hidden", "type": "string", "when": [{"key": "n", "op": "eq", "value": 99}]}]})
        await self.forms.text(self.thread, "not-a-number")
        self.bridge.client.request.assert_not_awaited()
        await self.forms.text(self.thread, "7")
        self.bridge.client.request.assert_awaited_once_with("POST", "/api/session/ses_test/form/form_a/reply", body={"answer": {"n": 7}})
