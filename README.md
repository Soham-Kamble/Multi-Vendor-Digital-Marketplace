# Digital Marketplace

A multi-vendor Django marketplace for listing digital products, accepting INR payments through Razorpay, and reporting seller revenue. The web app uses Django sessions. The REST API uses Django REST Framework and rotating JWT refresh tokens.

[Source repository](https://github.com/Soham-Kamble/Multi-Vendor-Digital-Marketplace) · [Existing Render demo](https://multi-vendor-digital-marketplace.onrender.com)

## One-minute sandbox demo

```sh
python manage.py test myapp.test_fulfillment.FulfillmentTests.test_sandbox_journey_and_duplicate_capture_deliver_only_original_file --settings=mysite.test_settings -v 2
```

This self-contained demo uploads a seller ZIP, starts checkout with a simulated Razorpay response, and delivers the same signed capture event twice. It checks that the buyer can download the exact purchased version, a second account cannot open the link, and seller revenue is counted once. Run the storefront locally to see the same order and receipt screens. Use separate seller and buyer accounts and Razorpay Test Mode for the interactive flow.

## What you can try

- Browse, search, or sort active listings. Seller dashboards support creating, editing, archiving, and restoring listings.
- Check out as a signed-in buyer. A captured payment can be confirmed by the browser or by a signed Razorpay webhook. Both paths update the order and seller totals in one transaction. Callback retries do not add sales.
- View pending and paid orders, recheck a pending payment without starting another checkout, and download a branded payment receipt. Paid buyers can download the PDF or ZIP version attached when they checked out. Seller reports show INR revenue and a 30-day daily breakdown.

## Local setup

Run these commands from the directory containing `manage.py`, using a working Python 3.13 installation.

```sh
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
```

On macOS or Linux, activate with `source .venv/bin/activate`.

### Run locally with SQLite

```sh
python manage.py migrate --settings=mysite.local_settings
python manage.py createsuperuser
python manage.py runserver
```

Open `http://127.0.0.1:8000/`. This profile uses a separate `db.local.sqlite3`. Set `RAZOR_KEY_ID` (starting with `rzp_test_`) and `RAZOR_SECRET_KEY` in `.env` to enable Razorpay test checkout. Set `DJANGO_LOCAL_SECRET_KEY` in `.env` if you want local sessions to survive server restarts.

Enter your password at the CLI prompts. The terminal hides it while you type. Use the new account at `http://127.0.0.1:8000/admin/`.

### Run with PostgreSQL and integrations

Create a local `.env` with these values for your environment.

```dotenv
DJANGO_SECRET_KEY=replace-with-a-generated-secret
DEBUG=True
DATABASE_URL=postgresql://user:password@localhost:5432/marketplace
ALLOWED_HOSTS=localhost,127.0.0.1
```

Add the following when testing the corresponding integrations. Keep Razorpay in Test Mode while validating checkout.

| Variables | Used for |
| --- | --- |
| `RAZOR_KEY_ID`, `RAZOR_SECRET_KEY` | Creating Razorpay orders and checking capture status |
| `RAZOR_WEBHOOK_SECRET` | Verifying `payment.captured` at `/payments/razorpay/webhook/` |
| `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET` | Uploading listing images |

```sh
python manage.py migrate
python manage.py runserver --settings=mysite.settings
```

To create a superuser for this database, use `python manage.py createsuperuser --settings=mysite.settings`.

Razorpay capture is configured in the merchant dashboard. The webhook URL must be reachable by Razorpay and use the same signing secret configured in the app. See the [Razorpay checkout guide](https://hdfcbank-collectnow-docs.razorpay.com/payments/server-integration/python/integration-steps/) and [webhook validation guidance](https://hdfcbank-collectnow-docs.razorpay.com/webhooks/validate-test/).

To test on desktop, choose Card with a documented test card or Netbanking with a mock bank when those methods are available. Use `success@razorpay` in Test Mode when Checkout offers a UPI ID field. Razorpay's desktop UPI flow can present a QR code instead of the mobile flow. See the [Razorpay test payment guide](https://hdfcbank-collectnow-docs.razorpay.com/payments/server-integration/python/integration-steps/) and [UPI platform support](https://hdfcbank-collectnow-docs.razorpay.com/payments/payment-methods/upi/upi-intent/).

## Storefront styles

Django serves the compiled Tailwind stylesheet from `myapp/static/myapp/marketplace.css`. Running the app with `runserver` or collecting static files uses that stylesheet directly.

After changing a template's utility classes or the theme, regenerate the stylesheet from the repository root with the [Tailwind CSS v3.4.17 standalone CLI](https://github.com/tailwindlabs/tailwindcss/releases/tag/v3.4.17). Use your downloaded executable's name or path in place of `tailwindcss`.

```powershell
tailwindcss --config tailwind.config.js --input scripts/marketplace.tailwind.css --output myapp/static/myapp/marketplace.css --minify
```

The color tokens, typography, and motion live in `tailwind.config.js`. Shared button, badge, and form styles live in the source stylesheet. Chart.js loads on Sales when there are daily totals. The daily totals are available as a text list if the chart cannot load.

## Regression tests

```sh
python manage.py test --settings=mysite.test_settings
python manage.py makemigrations --check --dry-run --settings=mysite.test_settings
```

The default suite uses an in-memory SQLite database and test payment signatures. Set `MARKETPLACE_TEST_DATABASE_URL` to a disposable PostgreSQL instance to run the same suite plus the simultaneous payment confirmation test. Django creates and drops a test database. Tests stub calls to Razorpay and Cloudinary, and a migration test starts from the previous schema with sample legacy orders.

The [GitHub Actions workflow](.github/workflows/tests.yml) runs the tests on PostgreSQL for pushes and pull requests. To reproduce the performance check, run `python scripts/benchmark_marketplace.py`. It uses a disposable test database with 6,000 synthetic listings and 24,000 orders, reports local p95 response timings and HTML sizes, and prints the query plan for the first page of buyer history. Set `MARKETPLACE_TEST_DATABASE_URL` to run it on PostgreSQL.

One local PostgreSQL 18 run measured 49 ms p95 and 9.5 KB of HTML for the first 12 purchases. The same endpoint with all 1,200 buyer orders on one page took 1,062 ms p95 and returned 757 KB. The catalog search measured 33 ms p95. These are in-process test-client measurements with synthetic data. The purchase query used the buyer-and-date index.

## REST API

Use `Authorization: Bearer <access_token>` for protected routes.

| Method | Route | Access |
| --- | --- | --- |
| POST | `/api/auth/register/`, `/api/auth/login/`, `/api/auth/refresh/` | Public |
| POST | `/api/auth/logout/` | Signed in |
| GET | `/api/products/`, `/api/products/<id>/` | Public |
| POST | `/api/products/create/` | Signed in |
| PUT | `/api/products/<id>/edit/` | Listing owner |
| DELETE | `/api/products/<id>/delete/` | Listing owner. Archives the listing |
| GET | `/api/dashboard/`, `/api/sales/`, `/api/purchases/` | Signed in. Scoped to the account |

The catalog accepts `q`, `sort` (`newest`, `price_low`, or `price_high`), and `page`. It returns an array of up to 20 products with `X-Total-Count` and `X-Total-Pages` headers. Prices and order amounts in item-level JSON responses are decimal strings such as `"99.99"`.

## Deploy and migrate

Set the production environment variables, use a fresh database backup before migrating existing data, and run `python manage.py migrate` and `python manage.py collectstatic --noinput`. On Render, the app reads the assigned hostname and uses forwarded HTTPS. A WSGI start command for the included Waitress dependency is `waitress-serve --listen=0.0.0.0:$PORT mysite.wsgi:application`.

Set `PRIVATE_DOWNLOAD_ROOT` to a persistent, non-public filesystem path on the deployment. The default for local development is `private_downloads/` beside `manage.py`. Every instance that serves downloads needs access to the same private files. Download links expire after five minutes and require the signed-in buyer. New uploads apply to future checkouts. Older orders with no attached file continue to show their receipt.

Legacy orders remain in the database and seller reports. Account-level history and receipts require a verified buyer link. The migration leaves email-only orders unassigned because the older checkout accepted an editable email. It rebuilds listing totals from recorded paid orders. Historical amounts preserve the precision originally stored. Check legacy records against the gateway before offering account-level access or correcting past totals.

Refunds and seller payouts are outside the implemented flow.
