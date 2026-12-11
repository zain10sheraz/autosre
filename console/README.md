# console

Next.js 15 console: public landing page (`/`), sign-in (`/login`), and a protected dashboard (`/dashboard`: incidents, live agent trace, approvals, benchmark).

Sign-in uses the API's `POST /auth/login` (account from `AUTOSRE_ADMIN_EMAIL` / `AUTOSRE_ADMIN_PASSWORD` in `.env`). The session token is kept in `localStorage`; an expired or invalid one sends you back to `/login`.
