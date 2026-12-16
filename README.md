# BHA Social Hub: free setup on Oracle Cloud

This is your own connector. It links your **Facebook Page, Instagram, TikTok and YouTube** to Claude and gives you one dashboard page for all of them. It runs on Oracle Cloud's **Always Free** server, so it costs **Rs 0 a month**.

Once it's set up, you just talk to Claude:

> "Make an Instagram reel and TikTok from this video, write a caption with good hashtags, and schedule it at the best time."
> "Show me unanswered comments and messages and draft replies."
> "When is the best time to post on Facebook this week?"

Setup takes about **1–1.5 hours, once**. You never need to type commands into a server.

---

## What you'll need
- A **GitHub** account (free): github.com
- An **Oracle Cloud** account (free): cloud.oracle.com/free. You'll need a real **credit or debit card**, used only to verify you. Prepaid or virtual cards aren't accepted. You won't be charged on the free tier.
- Your Facebook login (an admin of the BHA Page), your TikTok login and your YouTube channel's Google login.

---

## Step 1: Put the code on GitHub (5 min)
1. Unzip `bha-social-connector.zip`.
2. On github.com click **+ → New repository**. Name it `bha-social-hub` and choose **Public**. The code contains no passwords or keys; those are only ever saved on your own server. Click **Create repository**.
3. Click **"uploading an existing file"**, drag in **everything inside** the unzipped folder, and click **Commit changes**.

## Step 2: Prepare the install script (1 min)
1. Open `oracle-install.sh` (from the unzipped folder) in **Notepad**.
2. Find this line near the top:
   `GITHUB_REPO="YOUR-GITHUB-NAME/bha-social-hub"`
   Replace `YOUR-GITHUB-NAME` with your GitHub username, for example `GITHUB_REPO="hafeezkk/bha-social-hub"`.
3. Save the file.

## Step 3: Create your free Oracle account (10 min)
1. Go to **cloud.oracle.com/free → Start for free** and sign up.
2. **Home Region:** pick **India West (Mumbai)**, or **UAE East (Dubai)** if Mumbai isn't offered. Choose carefully: it can't be changed later, and a closer region means a faster server.
3. Finish the card check and wait for the "account ready" email.

## Step 4: Create the server (10 min)
1. In the Oracle console, open the menu **☰ → Compute → Instances → Create instance**.
2. **Name:** `bha-social-hub`
3. **Image and shape → Edit:**
   - Image: **Change image → Ubuntu → Canonical Ubuntu 24.04**.
   - Shape: **Change shape → Virtual machine → Specialty and previous generation → VM.Standard.E2.1.Micro**. It's marked **"Always Free-eligible"**.
   - (Alternative: **Ampere → VM.Standard.A1.Flex**, 1 OCPU / 6 GB. It's faster but sometimes says "out of capacity". If it does, use the Micro.)
4. **Networking:** leave the defaults, which create a new network and public subnet. Make sure **"Assign a public IPv4 address"** is **Yes**.
5. **Add SSH keys:** choose **"Generate a key pair for me"** and click **Save private key**. Keep the file somewhere safe; you won't need it, but it's your spare key.
6. Scroll down and click **Show advanced options → Management → Initialization script → "Paste cloud-init script"**. Paste the **whole contents** of your edited `oracle-install.sh`.
7. Click **Create**. On the instance page, copy the **Public IP address** (it looks like `129.151.20.33`).

## Step 5: Open the web door (3 min)
Oracle blocks web traffic until you allow it:
1. On the instance page, under **Primary VNIC**, click the **Subnet** link.
2. Open **Security** (or **Security Lists**), then click **Default Security List**.
3. Click **Add Ingress Rules** and fill in:
   - Source CIDR: `0.0.0.0/0`
   - IP Protocol: **TCP**
   - Destination Port Range: `80,443`
4. Click **Add Ingress Rules**.

## Step 6: Open your dashboard (wait 10 min first)
The server installs everything by itself. **Wait about 10 minutes**, then:
1. Type your Public IP in the browser, for example `http://129.151.20.33`. It will jump to your permanent address, which looks like **`https://129-151-20-33.sslip.io`**. That's **YOUR-ADDRESS**; bookmark it.
2. **Choose a dashboard password** on the welcome page and write it down. Do this right away, because the first person to open the page sets the password.
3. Log in with username **admin** and your password. You'll see four cards saying "Not connected".

> If the page doesn't open after 15 minutes, check Step 5, then wait 5 more minutes. Getting the free HTTPS certificate sometimes takes a little longer.

## Step 7: Developer apps (about 45 min in total)
On the dashboard, click **Settings & app keys**. That page shows **every address you need to copy**: the redirect URIs, privacy URL, terms URL and website. Keep it open in one tab and follow the steps below in another. After each app, paste its keys into the Settings page and click **Save**.

### A. Facebook + Instagram (20 min)
> Your Instagram must be a **Professional (Business or Creator)** account **linked to your Facebook Page**. Yours already is.
1. Go to **developers.facebook.com → My Apps → Create App**. Name it `BHA Social Hub`. For the use case choose **Other**, then type **Business**, and click **Create**.
2. Add these products: **Facebook Login for Business**, **Instagram** (choose "API setup with Facebook login"), and **Messenger**.
3. **Facebook Login for Business → Settings → Valid OAuth Redirect URIs**: paste the **Meta** address from your Settings page and click **Save**.
4. **App settings → Basic**: paste the Privacy and Terms URLs, copy the **App ID** and **App Secret**, and click **Save changes**.
5. On your Settings page, paste the **Meta App ID** and **Meta App Secret** and click **Save**.
6. On the dashboard, click **Connect Facebook & Instagram**, log in, **tick your BHA Page and Instagram account**, and allow everything.

✅ No Meta review is needed. The app stays in "Development" mode, which is enough for managing your own Page.

### B. YouTube (15 min)
1. Go to **console.cloud.google.com**, create a project named `BHA Social Hub`, and select it.
2. **APIs & Services → Library**: search for **YouTube Data API v3** and click **Enable**.
3. **OAuth consent screen** (also called "Google Auth Platform"): choose External, app name `BHA Social Hub`, and your email. Under **Audience**, add your email as a **Test user**, then click **Publish app → In production**. This stops your login from expiring every 7 days.
4. **Credentials → Create credentials → OAuth client ID → Web application**. Under **Authorized redirect URIs**, paste the **Google / YouTube** address from your Settings page and click **Create**.
5. Paste the **Client ID** and **Client secret** into your Settings page and click **Save**.
6. On the dashboard, click **Connect YouTube** and pick the account **that owns the channel**. When Google says "hasn't verified this app", that's expected for your own app: click **Advanced → Go to BHA Social Hub** and allow it.

### C. TikTok (15 min + TikTok's review)
1. Go to **developers.tiktok.com → Manage apps → Connect an app** and name it `BHA Social Hub`. Category: Education. Paste the Privacy, Terms and Website addresses from your Settings page. Platform: **Web**.
2. **Add products:** **Login Kit** and **Content Posting API**, with **Direct Post** turned on.
3. In Login Kit, add the **TikTok** redirect address from your Settings page.
4. Scopes: `user.info.basic`, `user.info.stats`, `video.list`, `video.upload`, `video.publish`.
5. Paste the **Client key** and **Client secret** into your Settings page and click **Save**.
6. Switch the app to **Sandbox** and add your TikTok account as a **Target user**. On the dashboard, click **Connect TikTok**.
7. Click **Submit for review**. Until TikTok approves (usually 1–2 weeks), TikTok posts go up as **private ("Only me")**. After approval, set **TikTok posting mode** to `PUBLIC_TO_EVERYONE` on the Settings page.

## Step 8: Add it to Claude (2 min)
1. On the dashboard, copy the long link in the **"Connect to Claude"** box.
2. In Claude, go to **Settings → Connectors → Add custom connector**. Name it **BHA Social Hub**, paste the link, and click **Add**.
3. In a new chat, say: *"Check my BHA Social Hub connection status."* 🎉

---

## What it can do

| | Facebook | Instagram | TikTok | YouTube |
|---|---|---|---|---|
| Post photos, carousels, videos, reels, stories | ✅ | ✅ | ✅ video | ✅ video / Shorts |
| Schedule ("at the best time" or a set time) | ✅ | ✅ | ✅ | ✅ |
| Read & reply to comments | ✅ | ✅ | ❌* | ✅ |
| Read & reply to messages | ✅ Messenger | ✅ (within 24 h) | ❌* | – (no DMs on YouTube) |
| Best-time analysis from your own data | ✅ | ✅ | ✅ | ✅ |
| Hashtag research | ✅ | ✅ live top-post data | via Claude web search | via Claude web search |

\*TikTok doesn't let any outside app read comments or DMs on a normal developer app.

**Best time to post:** Every 6 hours, the hub pulls your recent posts and their likes, comments, shares and views. It works out which days and hours get your audience's best response and shows it as a heat map on the dashboard. Until you have about 15 posts on a platform, it mixes your data with typical evening peaks for Pakistan.

**Media:** Upload photos or videos on the dashboard (up to 1 GB), or ask Claude to fetch them from a link, such as a Canva export.

## Looking after it
- **Updates:** if Claude gives you new code, replace the files on GitHub, then click **Update from GitHub** on the dashboard. Your accounts and data are kept.
- **A card turns red:** click **Reconnect**. Facebook links can expire after a password change.
- **A scheduled post failed:** the "Scheduled posts" table shows the reason.
- **Keep the Claude connector link private.** Anyone who has it can post as BHA.
- **Oracle "idle" rule:** on free-only accounts, Oracle can stop servers that look idle (very low CPU and network use over 7 days). The hub uses very little CPU, so it could be flagged. Oracle emails you first. To rule this out completely, upgrade the account to **Pay As You Go** (☰ → Billing → Upgrade and Manage Payment). Always Free resources stay free after upgrading. Also set a **$1 budget alert** (☰ → Billing → Budgets) so you'd be warned before any charge.
