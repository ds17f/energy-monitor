# Home energy monitor

This tool shows the hourly electricity use of a house on SRP (Salt River Project, Arizona). It is a web page with a small server. It helps you see the effect of a change, for example a new pump schedule, a new EV charge time, or a new price plan.

The main measure is usage in kWh by hour. Cost is secondary. A plan change can change the cost with no change in usage.

The server stores the data in SQLite. It gets new data from SRP each day. It needs no outside service and no CDN.

## What the page shows

1. Tiles: average kWh per day for the last 7 days, compared with the same days last year and with the 30 days before the latest change. The tiles also show the share of kWh in the super off-peak hours (8 a.m. to 3 p.m.) and in the on-peak hours (6 p.m. to 9 p.m. on weekdays).
2. Average load by hour, before and after a change. Select the change, the window, and the day type.
3. Daily kWh with a 7-day average and markers for the changes.
4. A heatmap of the day and the hour.
5. Year over year: each month of each year on one chart.
6. Cost (collapsed): the billed cost for each month, and the same usage priced on E-23 and on E-28.

Each chart has a data table. Push "Show data table" to see it.

A "day" in all totals is a day with all 24 hours. A day in progress is not in the totals.

## Run on your computer

You need Python 3.13 or later. The server uses only the Python standard library. The SRP client needs `requests`.

```sh
pip install -r requirements.txt
SEED_CSV=path/to/srp-hourly-kwh.csv python -m energy_monitor
```

Open <http://localhost:8080>.

On the first start, the server makes the database in `data-local/`. It imports the seed CSV when the database is empty.

To import a CSV by hand, run this command:

```sh
python -m energy_monitor.seed path/to/srp-hourly-kwh.csv
```

To run one SRP update by hand, run this command:

```sh
python -m energy_monitor.update
```

To run the tests, run this command:

```sh
python -m unittest discover -s tests -t .
```

## Settings

Set these environment variables.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATA_DIR` | `./data-local` | Folder for the database |
| `SEED_CSV` | none | CSV for the first start |
| `EVENTS_FILE` | `events.json` | File with the dated changes |
| `UPDATE_AT` | `07:00` | Time of the daily update (America/Phoenix) |
| `HOST` | `0.0.0.0` | Listen address |
| `PORT` | `8080` | Listen port |
| `SRP_USERNAME`, `SRP_PASSWORD`, `SRP_ACCOUNT_ID` | none | SRP login |

## Set the dates of the changes

The changes (events) are private configuration. They are not in git.

1. On the first start, the server makes `events.json` from `events.example.json`. The example has no events. Git ignores `events.json`.
2. Open `events.json`.
3. Add one item to `events` for each change:

   ```json
   {"date": "2025-06-01", "label": "New AC unit installed", "kind": "hvac", "placeholder": false}
   ```

4. Save the file. The dashboard reads the file each time. You do not need to restart the server.

- `date` is YYYY-MM-DD. `label` is the text on the page. `kind` is a word that you select. `id` is optional.
- Set `placeholder` to `true` for a planned date. The page shows it as "planned".
- Events show as lines on the daily chart and the heatmap.
- You can keep the list empty. Then the page shows no lines. In the before and after chart, select "Pick a date" and set the date.

The before and after chart uses an event or a date that you pick. "Before" is the window before the date. "After" is the window from the date. The window is 14, 30, 60, or 90 days. If the data stops before the window ends, the window is shorter.

Weather changes the AC load. Compare the result with the same dates last year. The table under the chart shows this.

## SRP login

The daily update needs the SRP login. Put it in `.env`:

```sh
cp .env.example .env
```

Fill in `SRP_USERNAME`, `SRP_PASSWORD`, and `SRP_ACCOUNT_ID`. Do not commit `.env`.

If the login is not set, the update does nothing. It records the status `no_credentials`. The page shows this status.

The update code is in `energy_monitor/srp_client.py`. The update job loads this file only when it runs.

## How the update works

- The server runs the update each day at `UPDATE_AT`.
- The update fetches the data from 3 days before the latest stored day to yesterday. SRP corrects recent hours late.
- The update corrects stored hours and adds new hours.
- Each run is in the table `update_runs`. The page shows the last run.
- Push "Update now" on the page, or send `POST /api/update`, to start an update. Only one update can run at a time. A second request gets the code 409.

## API

All endpoints return JSON. Dates are YYYY-MM-DD.

| Endpoint | Gives |
| --- | --- |
| `GET /api/health` | `{"ok": true}` if the database is readable |
| `GET /api/status` | Data range, last update run, next update |
| `GET /api/events` | The dated changes |
| `GET /api/summary` | The data for the tiles |
| `GET /api/daily?start=&end=` | Daily kWh, daily cost, 7-day average |
| `GET /api/monthly` | Monthly kWh and cost |
| `GET /api/profile?start=&end=&daytype=` | Average kWh for each hour. `daytype` is `all`, `weekday`, or `weekend` |
| `GET /api/hourly?start=&end=` | Hourly series (maximum 800 days) |
| `GET /api/compare?event=<id>&days=30&daytype=all` | Before and after. You can use `date=` instead of `event=` |
| `GET /api/costs` | Billed cost and the cost on E-23 and E-28 for each month |
| `POST /api/update` | Starts an update. Gives 202, or 409 if one runs |

The plan prices are in `energy_monitor/plans.py`. They come from the SRP price sheets. They do not include taxes or the monthly service charge. Change them when SRP changes the prices.

## Deploy on the home server

The deployment follows the same method as `maker-inventory`. The container joins the Caddy network.

1. Make `.env` from `.env.example`.
2. Build the image and start the container:

   ```sh
   docker compose up -d --build
   ```

3. Add a Caddy site. Use `Caddyfile.example`. The app has no login. You must apply the LAN and WireGuard allowlist.
4. Reload Caddy.

Facts about the container:

- The container name is `energy-monitor`. It listens on port 8080 on the network `caddy_network`. It has no published port.
- The image has no usage data. Put your SRP CSV in `seed/srp-hourly-kwh.csv` on the server (or set `SEED_DIR`). Compose mounts it read-only at `/seed`. The server seeds an empty database from it on the first start.
- The data is in the Docker volume `energy_monitor_data`, at `/data`. Add this volume to the HomeLab backup.
- On the first start, the container copies `events.example.json` to `/data/events.json`. To change the dates, edit that file in the volume. The change shows at once.
- The root file system is read-only. The process runs as user 1000.
- The container logs are in the `json-file` format. They rotate at 10 MB, with 5 files.
- The health check calls `/api/health`.
