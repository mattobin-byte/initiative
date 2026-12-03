# 🎲 Initiative

**Never miss a UK Games Expo RPG session again.**

Initiative watches the UKGE RPG listings and:

- pings your phone when **new sessions** are added (louder if they match your watchlist)
- shouts the moment **booking opens** (RPG tickets go on sale Monday 1 February 2027)
- warns you when watchlist sessions are **nearly full** or **sold out**
- gives you a phone app listing every session with places left, search, day filters,
  ★ picks, clash warnings and a "share my picks" button for your group

It runs free on GitHub. Nothing to keep switched on at home.

---

## Setup (about 15 minutes, once)

### 1. Make the repository
1. Sign in to GitHub and click **+ → New repository**.
2. Name it `initiative`, set it to **Public** (needed for the free app hosting), and click **Create repository**.
3. On the empty repo page, click **uploading an existing file**.
4. Unzip `initiative.zip` on your computer, open the `initiative` folder, select **everything inside it**
   and drag it onto the upload page. Click **Commit changes**.

> **Mac users:** the `.github` folder is hidden in Finder. Press **Cmd + Shift + .** to show hidden
> files before selecting everything. Afterwards, check the repo shows a `.github` folder. If it
> doesn't, see *Troubleshooting*.

### 2. Choose your alert code
The alert code is the ntfy "topic" your phones subscribe to. Anyone who knows it can see the alerts,
so make it long and unguessable (Claude gave you one).

1. In the repo: **Settings → Secrets and variables → Actions → New repository secret**.
2. Name: `NTFY_TOPIC`  Secret: *your alert code*. Click **Add secret**.

### 3. Switch on the app
1. **Settings → Pages**.
2. Under *Build and deployment*: Source **Deploy from a branch**, Branch **main**, folder **/docs**. Save.
3. After a minute or two your app lives at `https://YOUR-USERNAME.github.io/initiative/`.

### 4. Start the watcher
1. Open the **Actions** tab. If asked, click **I understand my workflows, go ahead and enable them**.
2. Click **Watch UKGE RPG events → Run workflow → Run workflow**.
3. After a minute it should go green ✅, and ntfy will say *"Initiative is watching 🎲"*.

From then on it runs by itself every 30 minutes, and every 10 minutes from 31 Jan to 2 Feb.

### 5. Phones (you and your friends)
1. Install **ntfy** ([iPhone](https://apps.apple.com/app/ntfy/id1625396347) ·
   [Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy)), tap **+**, enter the alert code.
2. Open the app link, then **Share → Add to Home Screen** (iPhone, in Safari) or
   **⋮ → Install app** (Android).

To share: send your friends the app link and the alert code. Each person's ★ picks stay on their own phone.

---

## Everyday use

- **Watchlist:** edit `watcher/watchlist.txt` on GitHub (pencil icon). One word per line,
  matching titles, systems or GMs, e.g. `cthulhu`, `blades`, or a favourite GM's surname.
- **Run a check now:** Actions → Watch UKGE RPG events → Run workflow.
- **Alert sounds:** in ntfy, tap the topic → settings to choose sounds. Booking-open alerts
  are sent at top priority so they can break through Do Not Disturb if you allow it.

## Things to know

- **It's quick, but not instant.** GitHub sometimes starts scheduled runs late at busy times, so an
  alert can land 10–20 minutes after a change. For the most popular tables on booking day, use the
  alert as your starting gun and have your picks ready.
- **The site may change.** The scraper was written without access to the site's raw HTML, so it
  reads pages defensively. The first run saves copies to `debug/`. If the app shows no sessions or
  odd titles, you'll get a "needs a look" alert, and those debug files are what's needed to fix it.
- **Be polite.** It makes roughly one request per second, about 25 per run, which is gentler than a
  person browsing. Please don't crank the schedule up.
- Not affiliated with UK Games Expo. All booking happens on ukgamesexpo.co.uk.

## Troubleshooting

| Problem | Fix |
|---|---|
| No `.github` folder after uploading | **Add file → Create new file**, name it `.github/workflows/watch.yml`, and paste in the contents of that file from the zip. |
| Run fails at "Save snapshot" with a permission error | **Settings → Actions → General → Workflow permissions → Read and write**. |
| No notification | Check the `NTFY_TOPIC` secret matches the topic in the ntfy app exactly (it's case-sensitive). |
| App shows "Loading…" forever | Pages takes a few minutes the first time. Check **Settings → Pages** shows the live URL. |
| Schedule stopped after months | GitHub pauses idle schedules after 60 days. The watcher commits each run to prevent this, but if it happens, re-enable it in **Actions**. |
