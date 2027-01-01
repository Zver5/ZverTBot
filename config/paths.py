import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Корень проекта
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# -----------------------
# HASS
# -----------------------

HASS_DIR = PROJECT_ROOT / "hass"

STATS_DIR = HASS_DIR / "stats"
TRAFFIC_DIR = HASS_DIR / "traffic"
GEO_DIR = HASS_DIR / "geo"
BACKUP_DIR = HASS_DIR / "backup"

# -----------------------
# JSON
# -----------------------

STATS_JSON = Path(os.getenv("ZVERTBOT_STATS_JSON", str(STATS_DIR / "stats.json")))

USAGE_JSON = Path(os.getenv("ZVERTBOT_USAGE_JSON", str(TRAFFIC_DIR / "usage.json")))
ARCHIVE_JSON = Path(
    os.getenv("ZVERTBOT_ARCHIVE_JSON", str(TRAFFIC_DIR / "archive.json"))
)

GEOIP_JSON = Path(
    os.getenv("ZVERTBOT_GEOIP_JSON", str(GEO_DIR / "geoip.json"))
)

RCLONE_STATUS_JSON = Path(
    os.getenv(
        "ZVERTBOT_RCLONE_STATUS_JSON",
        str(BACKUP_DIR / "rclone_backup_status.json"),
    )
)

# -----------------------
# Scripts
# -----------------------

VPS_STATS_SCRIPT = STATS_DIR / "vps_stats.py"
STATS_HTTP_SCRIPT = STATS_DIR / "stats-http.py"

XRAY_TRAFFIC_SCRIPT = TRAFFIC_DIR / "xray-traffic-collect.py"

GEOIP_COLLECT_SCRIPT = GEO_DIR / "geoip-collect.py"

# -----------------------
# BOT DATA
# -----------------------

DATA_DIR = PROJECT_ROOT / "data"


AWG_USERS_JSON = Path(os.getenv("AWG_USERS_JSON", str(DATA_DIR / "awg_users.json")))
CLIENT_BINDINGS = Path(
    os.getenv("CLIENT_BINDINGS", str(DATA_DIR / "client_bindings.json"))
)
TICKETS_JSON = Path(os.getenv("TICKETS_JSON", str(DATA_DIR / "tickets.json")))
PENDING_BINDINGS = Path(
    os.getenv("PENDING_BINDINGS", str(DATA_DIR / "pending_bindings.json"))
)
BOT_HISTORY = Path(os.getenv("BOT_HISTORY", str(DATA_DIR / "bot_history.json")))

RU_GEO_CONF = DATA_DIR / "ru_geo.conf"

BOT_STATS_FILE = Path(os.getenv("BOT_STATS_FILE", str(DATA_DIR / "bot_stats.json")))
ASN_DB_PATH = DATA_DIR / "asn_types.json"

# Local GeoIP MMDB databases
GEOIP_CITY_DB = Path(
    os.getenv("GEOIP_CITY_DB", str(DATA_DIR / "geoip/dbip-city-lite.mmdb"))
)
GEOIP_ASN_DB = Path(
    os.getenv("GEOIP_ASN_DB", str(DATA_DIR / "geoip/dbip-asn-lite.mmdb"))
)

# -----------------------
# SYSTEM CONFIG PATHS
# -----------------------

# Xray
XRAY_CONF = Path(os.getenv("XRAY_CONF", "/usr/local/etc/xray/config.json"))
XRAY_ACCESS_LOG = Path(os.getenv("XRAY_ACCESS_LOG", "/var/log/xray/access.log"))


# NaiveProxy (Caddy with the Naive forward_proxy module)
NAIVEPROXY_CONF = Path(os.getenv("NAIVEPROXY_CONF", "/etc/naiveproxy/config.json"))
NAIVEPROXY_ACCESS_LOG = Path(
    os.getenv("NAIVEPROXY_ACCESS_LOG", "/var/log/naiveproxy/access.log")
)

# Hysteria 2
HYSTERIA_CONF = Path(os.getenv("HYSTERIA_CONF", "/etc/hysteria/config.json"))
HYSTERIA_CERT = Path(
    os.getenv("HYSTERIA_CERT", "/etc/hysteria/certs/current/fullchain.pem")
)
HYSTERIA_KEY = Path(
    os.getenv("HYSTERIA_KEY", "/etc/hysteria/certs/current/privkey.pem")
)

# AmneziaWG
AWG_DEFAULT_CONF = Path("/etc/amnezia/amneziawg/awg0.conf")


def resolve_awg_conf():
    """Resolve the AWG server config path.

    An explicit AWG_CONF environment value always has priority.
    Otherwise, use the native AmneziaWG config path.
    """
    env_value = os.getenv("AWG_CONF", "").strip()
    if env_value:
        return Path(env_value)

    return AWG_DEFAULT_CONF


AWG_CONF = resolve_awg_conf()


# -----------------------
# BACKUP
# -----------------------

BACKUP_SCRIPT = PROJECT_ROOT / "scripts" / "backup-to-yandex.sh"

BACKUP_REMOTE = os.getenv("BACKUP_REMOTE", "").strip()
BACKUP_ROOT_DIR = os.getenv("BACKUP_ROOT_DIR", "").strip()

CONFIG_BACKUPS_DIR = Path(
    os.getenv("CONFIG_BACKUPS_DIR", str(Path.home() / "config-backups"))
)


# -----------------------
# SSH / SECURITY
# -----------------------

SSH_HOME = Path(os.getenv("SSH_HOME", str(Path.home())))

SSH_AUTHORIZED_KEYS = SSH_HOME / ".ssh" / "authorized_keys"


# -----------------------
# TEMP FILES
# -----------------------

TMP_DIR = Path(os.getenv("ZVERTBOT_TMP_DIR", "/tmp"))


# -----------------------
# LOGS
# -----------------------

LOG_DIR = Path(os.getenv("ZVERTBOT_LOG_DIR", "/var/log"))

LOG_FILE = LOG_DIR / "zvertbot.log"
AUTH_LOG = LOG_DIR / "auth.log"
FAIL2BAN_LOG = LOG_DIR / "fail2ban.log"
