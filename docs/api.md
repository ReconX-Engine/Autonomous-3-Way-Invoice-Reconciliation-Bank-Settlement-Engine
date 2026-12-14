# Authentication and user management

All protected requests use `Authorization: Bearer <token>`. Login tokens are valid for 30 minutes.

| Method | Path | Access | Description |
|---|---|---|---|
| POST | `/auth/login` | Public | Sign in with email and password; returns `{"token":"...","user":{...}}` and sets the HttpOnly auth cookie |
| GET | `/auth/me` | Authenticated | Return the signed-in user's identity and role |
| PATCH | `/auth/profile` | Authenticated | Update the signed-in user's name, email, employee number, and phone |
| PATCH | `/auth/password` | Authenticated | Change password using current password and matching new-password confirmation |
| GET | `/users` | Administrator | List users |
| POST | `/users` | Administrator | Add a user |
| PATCH | `/users/{id}/role` | Administrator | Change a user's role |
| GET | `/admin/ocr/monitoring` | Administrator | Read Redis queue lag/pending jobs, worker heartbeats and resource use, recent OCR events, and active alerts |
| GET | `/email/gmail/connect` | Administrator | Start OAuth authorization for the shared Gmail mailbox |
| GET | `/email/gmail/callback` | Administrator | Complete authorization and register the mailbox |
| GET | `/email/messages?limit=10` | Administrator | Fetch recent inbox message metadata from the registered Gmail mailbox (`limit` 1–50) |

The Gmail inbox endpoint uses the read-only OAuth token from `GMAIL_TOKEN_FILE` and returns the latest message metadata for the active registered mailbox. It does not expose message bodies or attachment contents.

Create a user with `full_name`, `email`, `password`, `confirm_password`, and `role` (`administrator` or `clerk`). `employee_number` and `phone_number` are optional. The initial password is stored as a bcrypt hash. An administrator cannot demote their own account, and the final administrator cannot be demoted.

## Documents and Inbound Intake

| Method | Path | Access | Description |
|---|---|---|---|
| GET | `/pdf` | Public | List uploaded documents |
| GET | `/pdf/{id}/file` | Public | View an uploaded PDF inline |
| POST | `/pdf/submit` | Public | Upload a PDF and enqueue OCR; the response includes the job ID in the `X-OCR-Job-ID` header |
| DELETE | `/pdf/{id}` | Authenticated | Delete a document and its stored PDF file |
| POST | `/webhooks/gmail` | Public | Google Cloud Pub/Sub push notification webhook for Gmail |
| POST | `/email/sync` | Public | On-demand scan of Gmail inbox for new invoice attachments |
| GET | `/email/feed` | Public | List recent email-extracted inbound documents |
| GET | `/email/mailbox` | Public | Return active Gmail mailbox configuration |
| GET | `/inbound/{id}/file` | Public | View or download an inbound document file inline |
| DELETE | `/inbound/{id}` | Public | Delete an inbound document record and its stored file |
| POST | `/webhooks/telegram` | Public | Telegram document intake webhook |
| GET | `/telegram/feed` | Public | List non-deleted Telegram documents with linked PDF OCR status |

OCR job submission and status endpoints belong to the separate OCR service on port `8000`: `POST /jobs` accepts one PDF or image per request, and `GET /jobs/{job_id}` returns its status and result. The Go API's `/pdf/submit` route queues uploaded PDFs automatically. Telegram PDF, JPEG, and PNG submissions are also sent to the same `ocr:jobs` Redis stream. PDF OCR results are saved to the PDF database record; image-only jobs retain status and results in Redis for seven days, and the bot sends their job ID in its reply.
# Authentication and user management

All protected requests use `Authorization: Bearer <token>`. Login tokens are valid for 30 minutes.

| Method | Path | Access | Description |
|---|---|---|---|
| POST | `/auth/login` | Public | Sign in with email and password; returns `{"token":"...","user":{...}}` and sets the HttpOnly auth cookie |
| GET | `/auth/me` | Authenticated | Return the signed-in user's identity and role |
| PATCH | `/auth/profile` | Authenticated | Update the signed-in user's name, email, employee number, and phone |
| PATCH | `/auth/password` | Authenticated | Change password using current password and matching new-password confirmation |
| GET | `/users` | Administrator | List users |
| POST | `/users` | Administrator | Add a user |
| PATCH | `/users/{id}/role` | Administrator | Change a user's role |
| GET | `/email/gmail/connect` | Administrator | Start OAuth authorization for the shared Gmail mailbox |
| GET | `/email/gmail/callback` | Administrator | Complete authorization and register the mailbox |
| GET | `/email/messages?limit=10` | Administrator | Fetch recent inbox message metadata from the registered Gmail mailbox (`limit` 1–50) |

The Gmail inbox endpoint uses the read-only OAuth token from `GMAIL_TOKEN_FILE` and returns the latest message metadata for the active registered mailbox. It does not expose message bodies or attachment contents.

Create a user with `full_name`, `email`, `password`, `confirm_password`, and `role` (`administrator` or `clerk`). `employee_number` and `phone_number` are optional. The initial password is stored as a bcrypt hash. An administrator cannot demote their own account, and the final administrator cannot be demoted.

## Documents and Inbound Intake

| Method | Path | Access | Description |
|---|---|---|---|
| GET | `/pdf` | Public | List uploaded documents |
| GET | `/pdf/{id}/file` | Public | View an uploaded PDF inline |
| POST | `/pdf/submit` | Public | Upload a PDF and enqueue OCR; the response includes the job ID in the `X-OCR-Job-ID` header |
| DELETE | `/pdf/{id}` | Authenticated | Delete a document and its stored PDF file |
| POST | `/webhooks/gmail` | Public | Google Cloud Pub/Sub push notification webhook for Gmail |
| POST | `/email/sync` | Public | On-demand scan of Gmail inbox for new invoice attachments |
| GET | `/email/feed` | Public | List recent email-extracted inbound documents |
| GET | `/email/mailbox` | Public | Return active Gmail mailbox configuration |
| GET | `/inbound/{id}/file` | Public | View or download an inbound document file inline |
| DELETE | `/inbound/{id}` | Public | Delete an inbound document record and its stored file |
| POST | `/webhooks/telegram` | Public | Telegram document intake webhook |
| GET | `/telegram/feed` | Public | List recent Telegram-extracted inbound documents |

OCR job submission and status endpoints belong to the separate OCR service on port `8000`: `POST /jobs` accepts one PDF or image per request, and `GET /jobs/{job_id}` returns its status and result. The Go API's `/pdf/submit` route queues its uploaded PDF automatically. OCR status and extracted data for those documents are also saved to the PDF database record.
