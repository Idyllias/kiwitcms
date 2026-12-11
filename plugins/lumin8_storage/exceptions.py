from modernrpc.exceptions import RPC_INTERNAL_ERROR, RPCException

UNAVAILABLE_MESSAGE = "File storage is temporarily unavailable. Please try again later."


class StorageUnavailable(RPCException):
    """
    Azure Blob Storage cannot be reached or refused the credentials.

    The message is safe to show to users and never contains secrets. Subclassing
    RPCException makes django-modern-rpc return this message to RPC clients
    instead of a generic "Internal error".
    """

    def __init__(self, message=UNAVAILABLE_MESSAGE):
        super().__init__(RPC_INTERNAL_ERROR, message)

    def __str__(self):
        return self.message
