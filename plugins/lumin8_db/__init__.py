"""
Lumin8 overlay: PostgreSQL sign-in with a Microsoft Entra access token.

Azure Database for PostgreSQL flexible servers with password authentication
turned off only accept an Entra token as the password. Tokens last about an
hour, so a static ``KIWI_DB_PASSWORD`` cannot work. This package adds a Django
database backend that fetches a fresh token from the app's managed identity every
time a connection is opened. Nothing under ``tcms/`` is changed: it is wired in
through settings only (see ``plugins/tcms_settings_dir/lumin8_db.py``).
"""
