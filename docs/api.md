# Local FastAPI service

The service uses the existing desktop accounts, academic services and
`~/.sstu_routine/routine.db` for the OS user running it. A write changes the
same records you see in SSTU Prohor. Run the desktop app once to set up the
first administrator in Teacher Portal. Registration and account linking
continue to use the desktop workflow.

## Start and stop

Run from the project root using the desktop virtual environment.

```sh
.venv/bin/python -m pip install -r requirements-api.txt
.venv/bin/python -B -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On Windows use `.venv\Scripts\python.exe` for the interpreter.
Use one server process. Startup calls the desktop backup and schema initialization
code. Stop the server with Ctrl+C before restoring or replacing a database.
The desktop can start, save data and generate routines without the server
or any of the web packages.

Keep the server on loopback. This setup uses local HTTP and does not configure
TLS, remote access or replication between computers. The desktop reads SQLite
directly and detects committed API changes through its [live watcher](live-sync.md).

## Try a request

1. Open the [API overview](http://127.0.0.1:8000/) to check the server status,
   filter endpoints, or open the [health check](http://127.0.0.1:8000/health).
2. In [Swagger UI](http://127.0.0.1:8000/docs), open `POST /api/v1/auth/login`.
   Click **Try it out**, enter your teacher code or email in `identifier` and
   your password in `password`, then click **Execute**.
3. Copy the returned `access_token` into **Authorize**. Enter only the token.
   For a separate HTTP client, use the header `Authorization: Bearer <token>`.
4. Execute `GET /api/v1/auth/me` to verify your role. A linked teacher can
   use `GET /api/v1/me/timetable`. An administrator can try `GET /api/v1/departments`.
5. Execute `POST /api/v1/auth/logout` to revoke the token, then clear it
   from Swagger UI. The API leaves the desktop Remember Me file alone.

Use disposable test data for write experiments. Do not share session tokens.
The default login duration is 24 hours. Each authenticated request checks the
stored session and the active account. Missing or invalid credentials return
`401`. Insufficient access returns `403`.

## Operations

Paths below use the prefix `/api/v1`. All catalog and routine management
operations require Admin access.

| Path | Methods | Purpose |
| --- | --- | --- |
| `/auth/login`, `/auth/logout` | POST | Issue or revoke one session |
| `/auth/me` | GET | Read the current account and teacher link |
| `/me/timetable` | GET | Read the linked teacher's current Published classes |
| `/departments`, `/batches`, `/semesters`, `/teachers`, `/courses`, `/rooms`, `/offerings` | GET, POST | List records or create one and return its ID |
| Each catalog path followed by `/{record_id}` | PUT, DELETE | Submit the full edit form or delete a record subject to service constraints |
| `/routines` | GET, POST | List saved plans or create a Draft |
| `/routines/slots` | GET | Read working days and generated teaching slots |
| `/routines/{plan_id}/entries` | GET, POST | List scheduled slots or place a course offering |
| `/routines/{plan_id}/publish`, `/routines/{plan_id}/draft` | POST | Publish after validation or return to Draft |

An academic teacher record and a portal account have distinct IDs. Teacher
timetables use the account's existing link and the course offering's teacher.
An unlinked account gets `403`. The API does not accept a teacher ID to
switch the identity for this view.

Example placement body for a Draft. Substitute IDs from your own catalog.
The service checks working days, room and teacher conflicts, and slot lengths.

```json
{
  "semester_id": 1,
  "offering_id": 3,
  "room_id": 2,
  "day_of_week": "Sunday",
  "starting_slot_number": 1
}
```

Validation errors and service rule violations return `422`. Remaining database
integrity conflicts return `409`. Database failures return `503`. After a
successful change, fetch the latest list to see normalized values.

## Verification

The API tests use temporary databases. Run them from the project root after
installing the API dependencies and the test client.

```sh
.venv/bin/python -m pip install httpx==0.29.0
.venv/bin/python -B -m unittest -v tests.test_api
```
