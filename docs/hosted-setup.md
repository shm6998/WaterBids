# Setting up accounts and subscriptions on the hosted site

WaterBid runs in two modes:

- **Single-user (default).** No sign-in, SQLite in `data/`, every feature on. This is how it runs on your own computer.
- **Hosted.** Visitors sign in, each account has its own watchlist and saved searches, and Pro features require a subscription. Turned on by the secrets below.

Do the steps in order. Each one can be tested before moving on. Use **test mode** in Stripe until everything works.

## 1. Database: Neon

1. Sign up at [neon.tech](https://neon.tech) (free plan) and create a project named `waterbid`.
2. On the project dashboard, click **Connect** and copy the connection string (it starts with `postgresql://` and ends with `sslmode=require`).
3. Keep it for the `DATABASE_URL` secret. WaterBid creates its tables on first use.

## 2. Sign-in: Auth0

1. Sign up at [auth0.com](https://auth0.com) (free plan). Note your tenant domain, e.g. `waterbid.us.auth0.com`.
2. **Applications → Create Application** → name `WaterBid`, type **Regular Web Application**.
3. In its **Settings**:
   - **Allowed Callback URLs**: `https://waterbid.streamlit.app/oauth2callback, http://localhost:8501/oauth2callback`
   - **Allowed Logout URLs**: `https://waterbid.streamlit.app, http://localhost:8501`
   - Save. Copy the **Client ID** and **Client Secret**.
4. **Authentication → Social**: enable **Google** and **Microsoft Account**, and turn both on for the WaterBid application (Connections tab). Auth0's built-in development keys work for testing; before launch, replace them with your own Google and Microsoft app credentials (Auth0 links to instructions on each connection's page).
5. **Authentication → Database → Username-Password-Authentication**: make sure it is enabled for WaterBid. This provides email and password sign-up, password resets, and email verification.

## 3. Payments: Stripe

1. Sign up at [stripe.com](https://stripe.com). Stay in **Test mode** (toggle at the top).
2. **Product catalog → Add product**: name `WaterBid Pro`, recurring price **$3.00 USD monthly**. Copy the price ID (`price_...`).
3. **Developers → API keys**: copy the **Secret key** (`sk_test_...`).
4. **Settings → Billing → Customer portal**: click **Activate** so subscribers can cancel and update cards.
5. Test with card number `4242 4242 4242 4242`, any future date, and any CVC.

## 4. Email: Gmail app password

1. Use a Gmail account for sending alerts (a dedicated one such as `waterbid.alerts@gmail.com` is best).
2. Turn on **2-Step Verification** for it, then open [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) and create an app password named `WaterBid`.
3. Keep the 16-character password for `SMTP_PASSWORD`. Gmail allows about 500 emails a day.

## 5. Streamlit Cloud secrets

On [share.streamlit.io](https://share.streamlit.io), open the app's **⋮ → Settings → Secrets** and paste the contents of `.streamlit/secrets.toml.example` with your values. For `cookie_secret`, use a long random string (for example the output of `python -c "import secrets; print(secrets.token_urlsafe(32))"`). Set `ADMIN_EMAILS` to the address you sign in with. Save; the app restarts in hosted mode.

## 6. Daily job: GitHub Actions

In the GitHub repository, **Settings → Secrets and variables → Actions → New repository secret**, add each of:
`DATABASE_URL`, `SAM_API_KEY`, `STRIPE_SECRET_KEY`, `STRIPE_PRICE_ID`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`.

Then **Actions → daily → Run workflow** to test it. It runs automatically every day at 11:00 UTC. GitHub pauses scheduled workflows in repositories with no activity for 60 days; any push re-enables them.

## 7. Check everything

1. Open the site, sign in with Google, and confirm the sidebar shows your email and the Account page says Administrator.
2. Sign in with a second account (email and password), verify its email, and subscribe on the Account page using the test card. It should show **Pro**.
3. Save a search with daily email on, track a notice, and run the daily workflow. The first run records current matches; new matches arrive in later runs.

## Going live

Switch Stripe to live mode, create the live $3 price, and replace `STRIPE_SECRET_KEY` and `STRIPE_PRICE_ID` in both Streamlit and GitHub secrets. Before charging customers, publish Terms of Service and a Privacy Policy and add their links to Stripe (**Settings → Public details**).
