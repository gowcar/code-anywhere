"""Use the selected worker's local transport for internal HTTP clients."""
import os
import aiohttp
from src import config


def worker_client(port, timeout):
    options = {}
    if os.getenv("CODE_ANYWHERE_PRIVATE_API") == "1":
        roles = {config.GUARDIAN_PORT: "guardian", config.RUNTIME_BOT_PORT: "runtime"}
        if port not in roles:
            raise ValueError("Unknown private API port")
        path = config.IPC_DIR / f"{roles[port]}-api.sock"
        options["connector"] = aiohttp.UnixConnector(path=str(path))
    return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout), trust_env=False, **options)
