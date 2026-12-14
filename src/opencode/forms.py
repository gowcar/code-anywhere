"""Telegram buttons and text replies for OpenCode's public form protocol."""
from __future__ import annotations

import hashlib
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from .client import OpenCodeError


class Forms:
    def __init__(self, bridge):
        self.bridge = bridge
        self.dialogs = {}

    async def offer(self, thread, form):
        token = hashlib.sha256(form["id"].encode()).hexdigest()[:12]
        key = (thread["chat_id"], thread["topic_id"])
        current = self.dialogs.get(key)
        if current and current["form"]["id"] == form["id"]:
            return
        self.dialogs[key] = {"token": token, "form": form, "answer": {}, "index": 0}
        await self.show(thread)

    def field(self, dialog):
        fields = dialog["form"]["fields"]
        while dialog["index"] < len(fields):
            field = fields[dialog["index"]]
            visible = not field.get("hidden")
            for condition in field.get("when", []):
                equal = dialog["answer"].get(condition["key"]) == condition["value"]
                visible = visible and (equal if condition["op"] == "eq" else not equal)
            if visible:
                return field
            if "default" in field:
                dialog["answer"][field["key"]] = field["default"]
            dialog["index"] += 1
        return None

    async def show(self, thread):
        key = (thread["chat_id"], thread["topic_id"])
        dialog = self.dialogs[key]
        field = self.field(dialog)
        if field is None:
            try:
                await self.bridge.client.request("POST", f"/api/session/{thread['session_id']}/form/{dialog['form']['id']}/reply",
                                                 body={"answer": dialog["answer"]})
            except OpenCodeError as exc:
                if exc.status == 400:
                    dialog["index"], dialog["answer"] = 0, {}
                    await self.bridge.send(thread, "OpenCode 未接受这组回答，请按题目要求重新填写。")
                    await self.show(thread)
                    return
                if exc.status not in {404, 409}:
                    raise
            self.dialogs.pop(key, None)
            await self.bridge.send(thread, "回答已提交给 OpenCode。")
            return
        token = f"{dialog['token']}.{dialog['index']}"
        rows = []
        choices = field.get("options", [])
        if field["type"] == "boolean":
            choices = [{"value": True, "label": "是"}, {"value": False, "label": "否"}]
        selected = dialog["answer"].get(field["key"], [])
        for index, option in enumerate(choices[:80]):
            prefix = "✓ " if field["type"] == "multiselect" and option["value"] in selected else ""
            rows.append([InlineKeyboardButton(prefix + option["label"], callback_data=f"oc:f{token}:{index}")])
        if field["type"] == "multiselect":
            rows.append([InlineKeyboardButton("提交选择", callback_data=f"oc:f{token}:done")])
        if not field.get("required", False):
            rows.append([InlineKeyboardButton("跳过", callback_data=f"oc:f{token}:skip")])
        rows.append([InlineKeyboardButton("取消问题", callback_data=f"oc:f{token}:cancel")])
        text = f"{dialog['form']['title']}\n{field.get('title', field['key'])}"
        if field.get("description"):
            text += "\n" + field["description"]
        if not choices or field.get("custom"):
            text += "\n可直接发送文字回答此题。"
        await self.bridge.send(thread, text[:3500], reply_markup=InlineKeyboardMarkup(rows))

    async def callback(self, thread, token, value):
        key = (thread["chat_id"], thread["topic_id"])
        dialog = self.dialogs.get(key)
        if not dialog:
            await self.bridge.pending_forms(thread)
            return
        if f"f{dialog['token']}.{dialog['index']}" != token:
            await self.show(thread)
            return
        if value == "cancel":
            await self.bridge.client.request("DELETE", f"/api/session/{thread['session_id']}/form/{dialog['form']['id']}")
            self.dialogs.pop(key, None)
            return
        field = self.field(dialog)
        if value == "skip" and not field.get("required", False):
            dialog["index"] += 1
        elif value == "done" and field["type"] == "multiselect":
            dialog["answer"].setdefault(field["key"], [])
            dialog["index"] += 1
        else:
            choices = field.get("options", [])
            if field["type"] == "boolean":
                choices = [{"value": True}, {"value": False}]
            if not value.isdigit() or int(value) >= len(choices):
                return
            answer = choices[int(value)]["value"]
            if field["type"] == "multiselect":
                selected = dialog["answer"].setdefault(field["key"], [])
                selected.remove(answer) if answer in selected else selected.append(answer)
            else:
                dialog["answer"][field["key"]] = answer
                dialog["index"] += 1
        await self.show(thread)

    async def text(self, thread, text):
        dialog = self.dialogs.get((thread["chat_id"], thread["topic_id"]))
        if not dialog:
            return False
        field = self.field(dialog)
        kind = field["type"]
        try:
            value = int(text) if kind == "integer" else float(text) if kind == "number" else text
            if kind == "boolean":
                if text.lower() not in {"true", "false", "是", "否"}:
                    raise ValueError
                value = text.lower() in {"true", "是"}
            elif kind == "multiselect":
                value = [part.strip() for part in text.split(",") if part.strip()]
            elif kind == "external":
                await self.bridge.send(thread, "此项需要在同一 session 的 Web/CLI 完成。")
                return True
        except ValueError:
            await self.bridge.send(thread, "回答类型不匹配，请使用题目的按钮或输入相应数值。")
            return True
        dialog["answer"][field["key"]] = value
        dialog["index"] += 1
        await self.show(thread)
        return True
