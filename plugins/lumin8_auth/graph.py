"""
Microsoft Graph calls for people lookup, search and guest invitations (research R4).

The token comes from the Container App's managed identity (``DefaultAzureCredential``
in dev), so the app holds no secret. Response bodies are never logged.
"""

import base64
import json
import threading
import time
from dataclasses import dataclass
from importlib import import_module

import requests

from lumin8_auth.conf import current

GRAPH = "https://graph.microsoft.com/v1.0"
SCOPE = "https://graph.microsoft.com/.default"
SELECT = "id,displayName,mail,userPrincipalName"
LOOKUP_TIMEOUT = 10
SEARCH_TIMEOUT = 1.5
INVITE_TIMEOUT = 10
REQUIRED_ROLES = frozenset({"User.Invite.All", "User.ReadBasic.All"})


@dataclass(frozen=True)
class DirectoryPerson:
    id: str
    name: str
    email: str
    guest: bool


class DirectoryRejected(Exception):
    """Graph refused the request (4xx). ``reason`` is safe to show an administrator."""

    def __init__(self, reason):
        reason = (reason or "The directory refused the request")[:300]
        super().__init__(reason)
        self.reason = reason


class DirectoryUnavailable(Exception):
    """Graph or the credential could not be reached. Try again later."""

    def __init__(self, reason=""):
        super().__init__(reason)
        self.reason = reason


_client_lock = threading.Lock()
_clients = {}


def get_client():
    path = current().graph_client
    with _client_lock:
        if path not in _clients:
            module_name, class_name = path.rsplit(".", 1)
            _clients[path] = getattr(import_module(module_name), class_name)()
        return _clients[path]


def reset_client():
    with _client_lock:
        _clients.clear()


def _make_credential():
    # pylint: disable=import-outside-toplevel
    from azure.identity import DefaultAzureCredential, ManagedIdentityCredential

    config = current()
    if config.mode == "dev":
        return DefaultAzureCredential()
    if config.graph_mi_client_id:
        return ManagedIdentityCredential(client_id=config.graph_mi_client_id)
    return ManagedIdentityCredential()


def _person(item):
    upn = item.get("userPrincipalName") or ""
    return DirectoryPerson(
        id=str(item.get("id", "")).lower(),
        name=item.get("displayName") or "",
        email=(item.get("mail") or upn).lower(),
        guest="#EXT#" in upn,
    )


class GraphClient:
    def __init__(self):
        self._lock = threading.Lock()
        self._token = None
        self._token_expires = 0
        self._credential = None
        self._session = requests.Session()

    # -- credential ---------------------------------------------------------
    def token(self):
        with self._lock:
            if self._token and time.time() < self._token_expires - 300:
                return self._token
            try:
                if self._credential is None:
                    self._credential = _make_credential()
                access = self._credential.get_token(SCOPE)
            except Exception as err:  # pylint: disable=broad-exception-caught
                # azure-identity raises several unrelated types; never echo details
                raise DirectoryUnavailable(
                    f"no Graph token ({type(err).__name__})"
                ) from None
            self._token = access.token
            self._token_expires = access.expires_on
            return self._token

    # -- HTTP ---------------------------------------------------------------
    def _call(self, method, url, timeout, **kwargs):
        headers = kwargs.pop("headers", {})
        headers["Authorization"] = f"Bearer {self.token()}"
        try:
            response = self._session.request(
                method, url, headers=headers, timeout=timeout, **kwargs
            )
        except requests.RequestException as err:
            raise DirectoryUnavailable(type(err).__name__) from None
        if response.status_code >= 500:
            raise DirectoryUnavailable(f"Graph status {response.status_code}")
        if response.status_code >= 400:
            try:
                message = response.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                message = f"Graph status {response.status_code}"
            raise DirectoryRejected(message)
        try:
            return response.json()
        except ValueError:
            raise DirectoryUnavailable("Graph returned no JSON") from None

    # -- operations ---------------------------------------------------------
    def lookup(self, email):
        escaped = email.replace("'", "''")
        data = self._call(
            "GET",
            f"{GRAPH}/users",
            LOOKUP_TIMEOUT,
            params={
                "$filter": f"mail eq '{escaped}' or userPrincipalName eq '{escaped}'",
                "$select": SELECT,
            },
        )
        values = data.get("value") or []
        return _person(values[0]) if values else None

    def search(self, q):
        if len(q) < 3:
            raise ValueError("search needs at least 3 characters")
        escaped = q.replace("\\", "\\\\").replace('"', '\\"')
        data = self._call(
            "GET",
            f"{GRAPH}/users",
            SEARCH_TIMEOUT,
            params={
                "$search": f'"displayName:{escaped}" OR "mail:{escaped}"',
                "$top": "10",
                "$select": SELECT,
            },
            headers={"ConsistencyLevel": "eventual"},
        )
        people = []
        for item in (data.get("value") or [])[:10]:
            people.append(_person(item))
        return people

    def invite(self, email, display_name):
        body = {
            "invitedUserEmailAddress": email,
            "inviteRedirectUrl": current().public_url,
            "sendInvitationMessage": True,
        }
        if display_name:
            body["invitedUserDisplayName"] = display_name
        data = self._call("POST", f"{GRAPH}/invitations", INVITE_TIMEOUT, json=body)
        invited = data.get("invitedUser") or {}
        if not invited.get("id"):
            raise DirectoryUnavailable("Graph invitation returned no user id")
        return DirectoryPerson(
            id=str(invited["id"]).lower(),
            name=display_name or "",
            email=email,
            guest=True,
        )

    def get_user(self, oid):
        data = self._call(
            "GET", f"{GRAPH}/users/{oid}", LOOKUP_TIMEOUT, params={"$select": SELECT}
        )
        return _person(data)

    def token_roles(self):
        token = self.token()
        try:
            payload = token.split(".")[1]
            payload += "=" * (-len(payload) % 4)
            claims = json.loads(base64.urlsafe_b64decode(payload))
        except (IndexError, ValueError):
            return set()
        return set(claims.get("roles") or [])
