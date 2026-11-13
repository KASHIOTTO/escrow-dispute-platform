# Pact

A freelance marketplace where every milestone is held in an escrow smart contract and disputes are settled by a
jury of staked peers. Clients browse listings, order work or receive custom offers, and fund one milestone at a
time; contractors deliver against each milestone; either side can take a contested delivery to the court for
that category of work.

| Part | Stack | Folder |
|---|---|---|
| Contracts | Solidity 0.8.24, Foundry: `MilestoneEscrow`, `JuryToken`, `JurorCourt` (x5) | `contracts/` |
| API, indexer, keepers, seed | FastAPI, SQLAlchemy, PostgreSQL 15, Redis 7, BullMQ, web3.py | `backend/` |
| Web app | React 18, wagmi/viem, React Query, Vite | `frontend/` |
| Browser tests | Playwright | `e2e/` |

More detail: [docs/architecture.md](docs/architecture.md), [docs/deployment.md](docs/deployment.md) (public testnet), [docs/api-reference.md](docs/api-reference.md),
[docs/keepers.md](docs/keepers.md), [docs/test-plan-backend.md](docs/test-plan-backend.md).

## Run it

You need Docker Desktop and git. Nothing else: no MetaMask, no Pinata account.

```bash
git submodule update --init --recursive   # forge-std and OpenZeppelin, used when the contracts are deployed
cp .env.example .env                      # skip if you already have a .env (see "Your existing .env" below)
docker compose up --build
```

The first start takes a few minutes: it builds the images, compiles and deploys the contracts to a local Anvil
chain, creates the database and seeds demo data. It is ready when the log shows
`seed-1 ... Seeding finished` followed by the indexer and keeper starting.

| Open | What |
|---|---|
| http://localhost:5173 | Pact |
| http://localhost:8000/docs | API documentation (try requests with the Authorize button) |

Use `localhost`, not `127.0.0.1`, in the address bar. The site is dark by default; the ☀ / ☾ button in the
header switches to light mode (remembered per browser).

**Stop and resume.** `Ctrl+C` or `docker compose down` stops everything and keeps the data: accounts, orders,
messages, the chain and uploaded files are all still there after `docker compose up`.
**Start over.** `docker compose down -v` wipes the database, the chain and the files together; the next start
deploys and seeds from scratch.

**Coming from an older checkout?** Run `docker compose down -v` once before the first `up --build` so the demo
data (including the listing covers) is regenerated.

### Your existing .env

An older `.env` keeps working. Worth checking:

- `IPFS_MOCK`: with `true` (the new default) uploads stay in a local volume, which is all a demo needs. With
  `false` and real Pinata keys, uploads are pinned to IPFS for real.
- `JWT_SECRET`: set it (`openssl rand -hex 32`) or everyone is signed out whenever the API restarts.
- `COURT_COMMIT_SECONDS`, `COURT_REVEAL_SECONDS`, `COURT_APPEAL_SECONDS` (default 180 / 180 / 120) and
  `ESCROW_REVIEW_PERIOD_SECONDS` (default 3 days) are read when the contracts are deployed. To change them, edit
  `.env`, then `docker compose down -v` and start again.
- `ARBITRATOR_CONTRACT_ADDRESS`, `COURT_NAMES` and the old `VITE_CONTRACT_ADDRESS`-style variables are no longer used.

Secrets belong in `.env` only (it is git-ignored). Anything named `VITE_*` is shipped to the browser.

## Signing in

**Demo accounts (one click).** The sign-in page and the "Switch account" link in the dark bar at the top list
29 seeded accounts: 2 clients, 12 contractors and 15 jurors. The local chain signs for them, so no wallet
extension is needed. To play two sides at once, open a second browser profile or a private window and pick a
different account there. Each demo account can also sign in with its username and the password `pactdemo`.

Good starting points:

| Account | Why |
|---|---|
| Maya Chen (client) | Has an order with three milestones in different states, a request waiting for an answer, and an accepted order ready to fund |
| Daniel Okafor (client) | Has a delivery waiting for review (approve it, ask for a revision, or dispute it) and a custom offer to answer |
| Kofi Mensah, Hana Sato, Sofía Marín, Arjun Rao, Tomáš Novák (contractors) | The other side of those orders |
| Any juror | Already staked in all five courts |

**Your own wallet.** "Continue with wallet" signs you in with MetaMask (Sign-In with Ethereum). Add the local
network to MetaMask (RPC `http://localhost:8545`, chain id `31337`, symbol ETH) and import an Anvil key that the
demo does not use, for example account #31:
run `docker compose exec anvil cast wallet private-key "test test test test test test test test test test test junk" 31`.
A new wallet is asked to choose a username; in Settings it can also set a password, after which
"username + password" works on the sign-in page (payments still need the wallet).

## Everything you can do in the UI

### Browse (no account needed)
- **Home**: search box, the 12 categories, popular services.
- **Category bar / category pages**: pick a category, narrow by subcategory, filter by delivery time and
  budget, sort by rating, price or newest. Each category names the court that hears its disputes.
- **Search**: the box in the header searches titles, descriptions, tags, categories and contractor names.
- **Listing page**: gallery, description, three packages (Basic / Standard / Premium) with a comparison table,
  FAQ, the contractor's card, and reviews with a rating breakdown. "Save for later" adds it to **Saved**
  (account menu). "Contact contractor" opens a chat.
- **Profile** (click any name): about, languages, skills, education, stats, listings, and reviews received as
  contractor and as client.
- **How disputes work** (footer: "Courts and disputes"): the five courts with their fee, timers and juror count.

### Offer your services (contractor)
1. Account menu → **My listings** → **Create a listing** (a username is required first: Settings).
2. Fill in title, category and subcategory (this decides the court), search tags, up to three packages (price in
   ETH, delivery days, revisions, features), description, what you need from the client, FAQ and up to six images.
3. **Publish listing**. It appears in search right away. From **My listings** you can edit, pause (uncheck
   "Visible in search") or delete it.

### Order work (client)
1. On a listing choose a package and press **Continue**. Describe what you need. Optionally tick "Split the work
   into milestones" and set a title, amount and delivery time for each.
2. **Send request**. Nothing is charged yet. The contractor is notified.
3. When the contractor accepts, the order page shows **Fund milestone**. Pick the deadline (it defaults to the
   agreed delivery time; choose a few minutes from now to watch an automatic refund) and confirm. The amount
   moves from your wallet into the escrow contract.

### Answer requests and send custom offers (contractor)
- **Orders** lists requests. Open one and **Accept order** or **Decline** (with an optional message).
- In **Inbox**, open a conversation and press **Create an offer**: title, description, related listing and one
  or more milestones. The client sees an offer card in the chat and can accept or decline it on the order page.
- Whoever sent a request or offer can withdraw it before it is answered.

### Work through an order (order page)
- **Next** banner: tells each side what is expected of them now.
- **Milestones**: each shows its amount, state and deadline countdown.
  - Contractor: **Deliver work** (title, message, file). The file goes to IPFS and its fingerprint on-chain.
    **Deliver a revision** replaces a delivery the client has not approved. **Refund the client** cancels a
    milestone and returns the money.
  - Client: **Approve and release payment**, **Request a revision** (with a note), **Extend deadline**,
    **Reclaim funds** once a deadline has passed without a delivery, or **Open a dispute**.
  - If the client does nothing, the payment is released automatically when the review period ends; if nothing
    is delivered by the deadline, the client is refunded automatically. Both are done by the keeper service.
- **Add a milestone** (either side, any time after acceptance, even on a completed order): the other side
  agrees or declines; once agreed the client funds it. All milestones stay under the same agreement.
- **Chat** with the other side on the right, with file attachments; escrow events appear in it as system lines.
- **Summary**: agreed total, amount in escrow, released, refunded, the court, and the agreed terms as jurors
  would see them.
- **Activity**: every step, with the transaction hash for on-chain ones.
- **Reviews**: when the order completes, each side rates the other (1 to 5 stars and a comment). Ratings feed
  the listing and the profile.

### Orders, inbox, notifications, dashboard
- **Orders**: tabs for open, awaiting action, in progress, completed and cancelled; switch between buying and
  selling; each row shows milestone progress, the next deadline and unread messages.
- **Inbox**: direct conversations and one thread per order, with unread counts.
- **Bell**: order requests and answers, funding, deliveries, releases, refunds, proposed milestones, disputes,
  jury draws, reveal reminders, rulings and reviews. They also pop up live while you are on the site.
- **Dashboard** (account menu): what needs your attention, plus totals for selling and buying.
- **Settings**: profile (photo, display name, username, email, headline, about, country, skills, languages,
  website) and password.

### Disputes
1. On a delivered milestone either side presses **Open a dispute**, sees the court and its fee, and confirms.
   Three jurors are drawn immediately.
2. The **dispute page** (also under account menu → Disputes) shows the phase and countdown, the brief, the
   delivery, the evidence, and the jury. Both sides can **Add evidence** (title, explanation, file); it is
   stored on IPFS and recorded on-chain.
3. **Jurors vote.** The jury panel on the right names the drawn jurors. Sign in as each of them (Switch
   account), open **Jury duty** or the notification, choose a ruling (refund the client, pay the contractor, or
   split) and **Commit vote**. Votes are hidden.
4. **Reveal.** When voting closes (3 minutes by default) each juror presses **Reveal vote** on the same page,
   in the same browser profile: the browser keeps the secret that proves the vote.
5. **Appeal window.** The result is shown. Either party may **Appeal** for double the fee, which draws a jury
   of 7 (then 15, then 31) and repeats steps 3 and 4.
6. **Final ruling.** When the appeal window closes the keeper executes the ruling (there is also an
   "Execute it now" link). The escrow pays out, the milestone shows "Resolved by jury", jurors who voted with
   the majority earn the fee, and jurors who did not vote or voted against it lose part of their stake.

With the default timers a dispute without an appeal takes about 8 minutes.

### Jury duty
Account menu → **Jury duty**: your JURY balance, **Get 1,000 test JURY** (once per wallet), **Stake** and
**Unstake** per court (100 JURY minimum to be in a court's pool), cases waiting for your vote, fees earned with
**Withdraw fees**, and past cases with how you voted and whether you were slashed.

## Development

```bash
# Contracts
cd contracts && forge test

# Backend (Python 3.11+)
docker compose up -d db redis
cd backend && python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
export TEST_DATABASE_URL=postgresql+asyncpg://escrow_user:escrow_pass@localhost:5432/escrow_db
export TEST_REDIS_URL=redis://localhost:6379/15
pytest -m "not chain"        # unit, PostgreSQL and Redis tests
pytest --cov=app             # everything, including live-chain tests (needs anvil and forge on PATH)

# Frontend
cd frontend && npm install && npm run build
npm run sync-abi             # after changing a contract: forge build, then regenerate src/abis

# Browser journeys (needs Foundry and the backend venv active). Playwright starts its own chain, API and
# frontend on ports 8545, 8000 and 5173, so stop the compose services that use them first.
docker compose stop anvil backend indexer keeper frontend seed && docker compose up -d db
cd e2e && npm install && npx playwright install chromium && npx playwright test
```

Useful commands: `docker compose logs -f keeper` (deadline jobs), `docker compose logs -f indexer`,
`docker compose run --rm keeper python -m app.keepers status`.

Workflow: branch `feature/<name>` from `dev`, open the pull request into `dev`. Never push to `main`.
