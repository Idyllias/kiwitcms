# Contract: HTTP Endpoints (active when `KIWI_FILE_STORAGE=azure`)

Both routes are declared in `lumin8_storage.urls` ahead of `include("tcms.urls")`.
All other URLs, including JSON-RPC/XML-RPC, are unchanged.

## GET `{MEDIA_URL}<path>` (default `/uploads/<path>`)

Replaces upstream `ViewAttachment` + nginx `/ngx-uploads/`.

**Auth**: logged-in user with `attachments.view_attachment`. Otherwise `403`
(`raise_exception=True`, same as upstream). Anonymous users get `403` too, exactly as
upstream does today (no login redirect).

**Path rules**: URL-decoded; rejected with `404` if empty, absolute, contains `..`
segments, or NUL. Blob looked up as `prefix + path`.

**Responses**

| Case | Status | Body |
|------|--------|------|
| blob found | `200` | streamed in 1 MiB chunks |
| `If-None-Match` equals blob ETag | `304` | empty |
| blob missing | `404` | upstream 404 page |
| Azure unavailable | `503` | plain message "File storage is temporarily unavailable. Please try again later." + `Retry-After: 30` |

**Headers on 200**

| Header | Value |
|--------|-------|
| `Content-Type` | `image/png`, `image/jpeg`, `image/gif`, `image/webp` for `.png`, `.jpg`/`.jpeg`, `.gif`, `.webp` (case-insensitive); else `text/plain; charset=utf-8` |
| `Content-Disposition` | `inline; filename*=UTF-8''<percent-encoded basename>` |
| `Content-Length` | blob size |
| `ETag`, `Last-Modified` | from blob properties |
| `Cache-Control` | `private, no-cache` |
| `Content-Security-Policy` | `default-src 'none'; sandbox` |
| `X-Content-Type-Options` | `nosniff` (upstream `SecurityMiddleware`) |

Never: `Location` to Azure, `Set-Cookie` changes, blob metadata echoed.

## GET `/attachments/delete/<attachment_pk>/`

Wraps upstream `attachments.views.delete_attachment` (same URL, same permission rules,
same `?next=` redirect). Runs it inside `transaction.atomic()` in strict delete mode.

| Case | Result |
|------|--------|
| Azure OK | Same as upstream: blob deleted, row deleted, success message, redirect `next`. |
| Azure unavailable (on `exists()` or `delete()`) | Transaction rolled back, row and blob untouched, `messages.error("File storage is temporarily unavailable…")`, redirect `next`. |
| Blob already missing | Row deleted, success (FR edge case). |

## Upload endpoints (unchanged URLs)

`POST /attachments/add-for/<app>/<model>/<pk>/` and RPC `*.add_attachment` keep their
contracts. New failure mode when Azure is unavailable, handled by
`StorageUnavailableMiddleware.process_exception`:

| Request | Response |
|---------|----------|
| header `X-Return-Form-Errors` present (UI upload widget) | `400` JSON `{"attachment_file": ["File storage is temporarily unavailable. Please try again later."]}` |
| plain form POST | `messages.error(...)` + redirect to `next` |
| JSON-RPC / XML-RPC | RPC error, message `"File storage is temporarily unavailable. Please try again later."` (raised through modernrpc) |

No `Attachment` row is created in any of these cases.

## URL values returned to clients

`Attachment.attachment_file.url` → `MEDIA_URL + <name>` (relative, same as local). RPC
`*.list_attachments` / `User.add_attachment` therefore return
`https://<kiwi-host>/uploads/...`, never an Azure URL.
