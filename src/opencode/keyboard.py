"""Telegram project controls based on the active OpenCode session."""
import asyncio

from src.telegram_ui import project_keyboard


async def session_keyboard(client, session_id):
    session, usage = await asyncio.gather(
        asyncio.wait_for(client.session(session_id), timeout=1.5),
        client.request('GET', f'/api/experimental/session/{session_id}/context/usage',
                       params={'topItems': '1', 'includeText': 'false'}, timeout=1.5),
        return_exceptions=True,
    )
    data = usage.get('data') if isinstance(usage, dict) else None
    window = data.get('window') or {} if isinstance(data, dict) else {}
    measured_model = window.get('model') or {}
    model = (session.get('model') or measured_model) if isinstance(session, dict) else measured_model
    measured, limit = window.get('measured'), window.get('limit')
    same_model = all(model.get(key) == measured_model.get(key) for key in ('id', 'providerID'))
    used = None
    if same_model and type(measured) is int and measured >= 0 and type(limit) is int and limit > 0:
        used = round(100 * measured / limit)
    return project_keyboard(model.get('id'), model.get('variant'), used)
