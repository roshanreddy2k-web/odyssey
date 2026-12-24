# Odyssey: where the data lives, backups and restore

## Where data lives
- Expenses and settlements: SQLite file `~/odyssey_data/odyssey.db` (outside the git folder, so `git pull`, `git clean` or a re-clone cannot touch it). Override with the environment variable `ODYSSEY_DB`.
- Every edit or delete is first copied into the `history` table in the same file, so nothing is ever truly lost.
- Crew members are fixed in the page. Balances are always recalculated from the expenses.
- Backups: `~/odyssey_backups/odyssey-YYYYMMDD-HHMMSS.db` (override with `ODYSSEY_BACKUP_DIR`).
  One is taken automatically after a save if the last one is over an hour old. The newest 30 are kept.
- Each browser also keeps a copy and a queue of unsent changes. Unsent changes are retried every 5 seconds and are never replaced by the server list.

## Safety rules built in
- The code never drops or recreates tables. A missing database file after first setup gives HTTP 503 instead of a new empty database.
- Each change is one transaction: commit on success, rollback on error.

## Daily backup
- If your PythonAnywhere account shows a **Tasks** tab with scheduled tasks: add a daily task running
  `python3 /home/YOURNAME/odyssey/flask_app.py backup`
- If not (free accounts created after 2026-01-15 have no scheduled tasks): the automatic after-save backups above still run, and you can download a full export any time:
  1. Web tab > Environment variables > add `ODYSSEY_ADMIN_TOKEN` = a long random string.
  2. Open `https://YOURNAME.pythonanywhere.com/api/export?token=THAT_STRING` and save the file.
  Do this before the trip ends and once a week.

## Restore
1. Bash console: `ls -lt ~/odyssey_backups | head`
2. `cd ~/odyssey && python3 flask_app.py restore ~/odyssey_backups/odyssey-YYYYMMDD-HHMMSS.db`
   (the current database is backed up first, and the backup is integrity-checked)
3. Web tab > Reload.

## Recover a deleted or edited expense
`sqlite3 ~/odyssey_data/odyssey.db "select ts,op,id,body from history order by n desc limit 20;"`
