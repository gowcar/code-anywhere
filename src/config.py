"""配置管理"""

import os
from pathlib import Path

from dotenv import load_dotenv

# 所有配置与密钥在 ~/.config/code-anywhere/config.env（./setup 生成，权限 600）；
# 仓库里的 .env 是旧位置，只补充配置文件里没有的项（兼容早期安装）
CONFIG_FILE = Path(os.getenv("CODE_ANYWHERE_CONFIG", str(Path.home() / ".config" / "code-anywhere" / "config.env")))
_NO_BOT_TOKEN = os.getenv("CODE_ANYWHERE_NO_BOT_TOKEN") == "1"
if _NO_BOT_TOKEN:
    # dotenv 默认不覆盖已有变量；空占位保证 Worker 不会从共享配置读入真实 token。
    os.environ["BOT_TOKEN"] = ""
load_dotenv(CONFIG_FILE)
load_dotenv(Path(__file__).parent.parent / ".env")

# Telegram
BOT_TOKEN = None if _NO_BOT_TOKEN else os.getenv("BOT_TOKEN")
if _NO_BOT_TOKEN:
    os.environ.pop("BOT_TOKEN", None)

_raw_users = os.getenv("ALLOWED_USERS", "0").strip()
ALLOWED_USERS = set(map(int, _raw_users.split(","))) if _raw_users else {0}
ALLOW_ALL = 0 in ALLOWED_USERS

# Telegram 群组（自动检测或从 .env 读取）
CHAT_ID: int | None = int(os.getenv("CHAT_ID", "0")) or None

# Hook HTTP
BOT_PORT = int(os.getenv("BOT_PORT", "5000"))
RUNTIME_BOT_PORT = BOT_PORT
WORKER_ROLE = os.getenv("CODE_ANYWHERE_ROLE", "runtime")
GUARDIAN_PORT = int(os.getenv("GUARDIAN_PORT", str(BOT_PORT + 1)))
if WORKER_ROLE == "guardian":
    BOT_PORT = GUARDIAN_PORT

# Guardian / multi-process IPC
GUARDIAN_THREAD_ID: int | None = int(os.getenv("GUARDIAN_THREAD_ID", "0")) or None
GUARDIAN_WORKSPACE = Path(
    os.getenv("GUARDIAN_WORKSPACE", str(Path.home() / "workspace" / "guardian"))
).expanduser()
IPC_DIR = Path(
    os.getenv("CODE_ANYWHERE_IPC_DIR", str(Path.home() / ".local" / "run" / "code-anywhere"))
)
PROCESS_STATE_DIR = Path(
    os.getenv(
        "CODE_ANYWHERE_PROCESS_STATE_DIR",
        str(Path.home() / ".local" / "state" / "code-anywhere"),
    )
)
GATEWAY_BOT_API_SOCKET = IPC_DIR / "telegram-gateway.sock"
GUARDIAN_WORKER_SOCKET = IPC_DIR / "guardian-worker.sock"
RUNTIME_WORKER_SOCKET = IPC_DIR / "runtime-worker.sock"
GATEWAY_DEDUPE_FILE = PROCESS_STATE_DIR / "gateway-updates.sqlite3"
GUARDIAN_DEDUPE_FILE = PROCESS_STATE_DIR / "guardian-updates.sqlite3"
RUNTIME_DEDUPE_FILE = PROCESS_STATE_DIR / "runtime-updates.sqlite3"


# 路径
PROJECT_ROOT = Path(__file__).parent.parent
STATE_ROOT = PROCESS_STATE_DIR / "guardian" if WORKER_ROLE == "guardian" else PROJECT_ROOT
STATE_ROOT.mkdir(parents=True, exist_ok=True)
STATE_FILE = STATE_ROOT / ".state.json"
LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)
