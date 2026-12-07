# Web app: reader account, limits and measurements

The details behind the README's [web interface](../README.md#web-interface) section.

Compose runs a small setup container before starting the web app. It uses the
local MariaDB socket, with networking disabled. It binds the reader's password
hash through the database driver and grants `SELECT` on the four project tables.
The web app sees only the reader password. To rotate it, update `.env`, run
`bash sql/migrations/006_reader_user.sh`, then run `docker compose up -d app`
to restart the app with the new password.

Measured on an Apple M4 (Docker Desktop, 2026-11-17): the image is 2.14 GB on disk
(0.48 GB to download; most of it is PyTorch and the embedding model, which is baked in, so
the container needs no internet). From `docker compose up -d` to a ready app: 3.5 s in the original setup, before the reader setup container was added.
After 20 searches the app container uses about 383 MiB of memory. Median time of a vector
search through the API, for questions it has not seen before: 61 ms in Docker,
22 ms with `serve.py` directly on the Mac (the embedding runs on the CPU in both;
Linux in Docker Desktop is slower). Docker and `serve.py` return the same passages in the
same order; the distances can differ in the 7th decimal (float rounding between the two
PyTorch builds).

**Run the web process outside Docker (the database still runs in Docker).**
After Quick start, from the active `.venv`:

```bash
bash sql/migrations/006_reader_user.sh  # create or update the reader
python -m pip install -r requirements-web.txt
# In Bash, enter the same value as WIKIREADER_PASSWORD in .env when prompted.
read -rsp 'Reader password: ' reader_password
printf '\n'
MARIADB_USER=wikireader MARIADB_PASSWORD="$reader_password" python src/web/serve.py
unset reader_password
# open http://127.0.0.1:8000
```

The app connects as `wikireader`, a user that can only read. It refuses to start with an
account that can write. Start it with `src/web/serve.py`, not plain `uvicorn`: plain
uvicorn believes the `X-Forwarded-For` header from 127.0.0.1, so anyone could reset their
rate limit.

The limits are kept in memory, per process:
- 30 searches per minute per client address (a compare search counts 3);
- 2 searches at a time, plus 4 waiting;
- 10 s per search.

With several worker processes, each one counts on its own. All settings are listed at the
top of [`src/web/app.py`](../src/web/app.py). `/api/live` says the process is up; `/api/ready`
also checks the database. Both services restart on their own after Docker restarts
(`restart: unless-stopped`); `docker compose stop` stops them.

The browser tests need a running app (with a higher `APP_RATE_LIMIT`, because they search
a lot) and `playwright-core`:
`APP_URL=http://127.0.0.1:8012 node --test tests/ui/app.test.mjs`.
