# Deploy Tailor Desk to Render

This deployment uses the Python application, authenticated username/password login, Gunicorn and SQLite on a persistent disk. It does not use the Sites Worker in `online/`.

1. Push the source to a private GitHub repository, excluding local data, test artifacts, credentials and the separate `online/` repository.
2. In Render, choose **New → Blueprint**, connect that repository and review `render.yaml`.
3. Review the paid Starter instance and 1 GB persistent disk costs before deploying. The SQLite configuration requires a persistent disk; do not switch it to a free ephemeral service.
4. Enter `TAILOR_ADMIN_PASSWORD` in Render's secret environment field (at least 16 characters). Username defaults to `admin`. Render generates the session secret. Do not put secrets in Git or chat.
5. Deploy. Health check is `/healthz`; the service binds to Render's `$PORT`. Confirm `/login` loads over HTTPS and `/api/state` requires login.
6. Sign in and add shop settings. Take regular backups from Settings. Only `/var/data/tailor.sqlite3` contains durable shop data.

Keep one instance and one Gunicorn worker, with four threads. This matches SQLite and the disk's single-instance model. The Linux process uses Asia/Karachi time. Login sessions expire after eight hours; logout revokes the server session. Authentication data is excluded from downloaded backups.

The existing offline and Sites installations have separate data. No automatic migration or sync is performed. If data already exists on Sites, download its JSON backup and convert it with `convert_online_backup.py` before a planned server restore. Do not overwrite a nonempty server database without backing it up first.

For a custom domain, set `TAILOR_PUBLIC_ORIGIN` to the HTTPS origin users will use. Cross-origin writes are rejected. The Render default domain is configured automatically.

## Local verification

Install `requirements.txt` in a virtual environment, then run `python -m unittest discover -s tests -v`. Gunicorn itself runs on Linux, not Windows. The desktop launcher remains dependency-free and unchanged.

References: https://render.com/docs/disks and https://render.com/docs/blueprint-spec
