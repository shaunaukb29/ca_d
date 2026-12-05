# Security

## Deploying publicly

OpenQuote accepts files from anyone who can reach it. Recommended setup:

- Serve it behind HTTPS and a reverse proxy that enforces **request rate limits**.
  The app limits upload size, analysis time, memory and concurrency, but has no
  per-visitor rate limiting.
- Set `OPENQUOTE_ADMIN_PASSWORD` to a long random value, or leave it unset to disable
  the admin panel entirely. There is no lockout on wrong guesses; rate-limit at the proxy.
- Run the Docker image (non-root user) rather than the bare process where you can.
- Uploaded part files are kept in memory only and never written to disk, apart from a
  temporary file during STEP parsing that is deleted immediately.
  Cached results store measurements only (size, volume, hole count), not the file.

## Reporting a vulnerability

Please open a private security advisory on the GitHub repository rather than a public issue.
