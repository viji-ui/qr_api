# Gas Cylinder Inspection API — API-only (no dashboard)

Flask + OpenCV backend. Receives QR images, decodes them, computes status,
returns results as JSON. No `templates/` folder, no root dashboard — pure API.

## Files
```
app.py
requirements.txt
Procfile
runtime.txt
```
That's it — no `templates/` directory needed for this build.

## Endpoints

| Method | Path              | Purpose                                                        |
|--------|-------------------|------------------------------------------------------------------|
| GET    | `/`               | Simple JSON service info (not a UI)                              |
| GET    | `/healthz`        | Health check                                                    |
| POST   | `/api/scan`       | Send already-decoded JSON payload directly                      |
| POST   | `/api/scan-qr`    | Upload ONE QR image (`multipart/form-data`, field `image`)      |
| POST   | `/api/scan-batch` | Upload MULTIPLE QR images / a folder (field `images`, repeated) |
| GET    | `/api/latest`     | Most recent scan                                                |
| GET    | `/api/history`    | Last 50 scans                                                   |
| GET    | `/api/stats`      | Totals: total / passed / due / failed / unknown                 |
| POST   | `/api/reset`      | Clear all in-memory state                                       |

## QR payload — no fixed schema required
Any JSON object encoded in the QR is accepted, stored, and returned as-is.
Two things are detected dynamically by scanning key *names* (not exact keys):
- **Status date**: first key containing `inspection`, `expiry`, `expire`,
  `valid`, or `due`. Formats: `YYYY-MM-DD`, `DD-MM-YYYY`, `DD/MM/YYYY`,
  `YYYY/MM/DD`, `MM/DD/YYYY`.
- **Display identifier**: first key containing `id`, `code`, `serial`, or
  `number`. Falls back to the first field if none match.

Status values: `safe` / `due` / `expired` / `unknown`.

## Deploy to Render
1. Push this folder to a GitHub repo.
2. Render → **New → Web Service** → connect the repo.
3. Build Command: `pip install -r requirements.txt`
4. Start Command: leave blank (Render reads `Procfile`)
5. Deploy → test:
   ```bash
   curl https://your-service.onrender.com/healthz
   ```

## Test it
Use the separate `gas-cylinder-test-ui.zip` (open `index.html` locally) or
your React Native app — point either at this service's Render URL.
