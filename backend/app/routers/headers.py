"""Reply headers shared by several routers."""

# Replies that carry a secret (a temporary password, a patient link) must never be kept by a browser or proxy cache
NO_STORE = {"Cache-Control": "no-store"}
