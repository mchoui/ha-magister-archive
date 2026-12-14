"""Constants for the Magister Archive integration."""

DOMAIN = "magister_archive"
VERSION = "1.0.3"

SOURCE_DOMAIN = "magister_school"

CONF_SOURCE_ENTRY = "source_entry_id"
CONF_SCHOOL = "school"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_TOTP_SECRET = "totp_secret"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_ADMIN_ONLY = "admin_only"

DEFAULT_SCAN_INTERVAL = 30  # minutes
MIN_SCAN_INTERVAL = 10
MAX_ATTACHMENT_BYTES = 100 * 1024 * 1024
MAX_MESSAGES_PER_FOLDER = 500

CARD_FILENAME = "magister-archive-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILENAME}"

SERVICE_SYNC = "sync"
SERVICE_REINDEX = "reindex"
