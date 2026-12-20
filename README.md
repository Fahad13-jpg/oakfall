# Oakfall

A restaurant website with real table booking, built with Django. The restaurant is fictional.

- **Guests** see the menu, filter it by diet, and book a table. They can change, cancel or add it to a calendar through a
  private link, or find it again with its reference and their email. They can also send questions and event inquiries.
- **Hosts** see each evening as a floor plan over time. They seat, finish, cancel or undo bookings, add phone bookings
  and walk-ins, search, and answer inquiries.
- **The owner** edits prices, marks dishes sold out, closes dates and manages staff accounts in the office.
- **Visitors** can open a read-only staff demo with guest details hidden.

## Run it

```
python -m venv .venv
.venv\Scripts\activate          # macOS or Linux: source .venv/bin/activate
pip install -r requirements.txt
python scripts/make_env.py      # writes .env with fresh secrets and a staff password
python manage.py migrate
python manage.py seed --sample-bookings
python manage.py runserver
```

Run the tests with `python manage.py test`.

## How a double booking is prevented

Availability shown in the browser can be out of date by the time someone presses Confirm. So every booking also
writes one `TableHold` row per half hour it occupies, and the database has a unique constraint on table and half hour.
If two requests pick the same table at the same moment, one insert fails and that request moves on to the next
suitable table. The tests start ten threads at once for the last table and check that exactly one wins.

## Security

| Risk | What the code does |
|---|---|
| Tampered requests | Every field and booking rule is checked on the server, whatever the browser sent |
| Cross-site scripting | Templates escape output. The content security policy allows no inline script or style |
| Forged form posts | CSRF tokens on every form, and changes only through POST |
| Guessing booking links | Links are signed with HMAC, kept out of caches and search, and not sent to other sites |
| Password guessing | Argon2 hashing, with login limits per address and per account |
| Spam bookings | Limits per address, a cap on upcoming bookings per email, and a honeypot field |
| Staff overreach | Permissions are checked in each view. Demo details are masked before they reach the template |
| Data kept too long | `purge_old` deletes guest details after 365 days, as the privacy page says |
| Accidental repeat | A request key makes a repeated submission return the same booking |
| Accountability | Every status change is recorded with who made it |

Production settings are the default. HTTPS redirect, HSTS and `__Host-` cookies are on unless `DEBUG=true`, and the app
refuses to start without a strong `SECRET_KEY`.

## Deploy

### Vercel and Neon

1. Create a Postgres database on Neon in AWS US East (N. Virginia) and copy its pooled connection string.
2. Import this repository on Vercel. `vercel.json` holds the setup: each deploy runs the migrations and the seed, and a
   daily job deletes old guest details and refills the sample bookings.
3. Add these for **Production** only, so preview deploys cannot reach the live data: `SECRET_KEY`, `DATABASE_URL`,
   `DEMO_MODE=true`, `TRUSTED_PROXY_COUNT=1`, `CRON_SECRET`, `OWNER_USERNAME` and `OWNER_PASSWORD`.
4. Once the owner account exists, remove `OWNER_PASSWORD`.

### Any other host with Python and Postgres

Set the values in `.env.example`, including `ALLOWED_HOSTS`, then:

- Build: `pip install -r requirements.txt && python manage.py collectstatic --noinput`
- Release: `python manage.py migrate && python manage.py seed`
- Start: `gunicorn config.wsgi`
- Daily: `python manage.py purge_old`, because the privacy page promises it

Set `TRUSTED_PROXY_COUNT` to the number of proxies that add to `X-Forwarded-For`. Too low and visitors share rate
limits. Too high and a visitor could dodge them. Confirmation emails are sent only when `EMAIL_HOST` is set.

## Credits

Photos from Unsplash, under the Unsplash license, and from rawpixel and StockSnap (Elliott Chau), under CC0. Typefaces: Young Serif and Hanken Grotesk, both under the SIL
Open Font License.
