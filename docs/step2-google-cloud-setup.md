# Step 2: Google Cloud setup (you do this part, about 10 minutes)

**Why:** Gmail won't let a program read your email unless Google knows about
that program. You register a small "app" in Google Cloud, and Google gives
you a file called `credentials.json`. That file says "this is the Gmail MCP
app". It does **not** contain your password. Your own login happens later,
in step 3, in your browser.

Everything here is free. You do not need to add a credit card.

---

## A. Create a project

1. Open https://console.cloud.google.com and sign in with the Gmail account you want to use.
2. At the top left, click the **project picker** (it may say "Select a project"), then **New Project**.
3. Name it `Gmail MCP` and click **Create**.
4. Make sure the new project is selected in the project picker before you continue.

## B. Turn on the Gmail API

1. In the search bar at the top, type **Gmail API** and open it.
2. Click **Enable**.

## C. Set up the consent screen

This is the screen Google shows when your app asks for access.

1. In the left menu (or search bar), go to **Google Auth Platform**.
   If it shows a **Get started** button, click it.
2. **App information:** App name `Gmail MCP`, User support email = your email. Click **Next**.
3. **Audience:** choose **External**. (Internal only works for company Google Workspace accounts.) Click **Next**.
4. **Contact information:** your email again. Click **Next**.
5. **Finish:** tick the box to agree to the policy, then **Continue** and **Create**.

## D. Add yourself as a test user (easy to miss!)

Your app is in "Testing" mode, so only listed test users can sign in.

1. In **Google Auth Platform**, open **Audience**.
2. Under **Test users**, click **Add users**, type your Gmail address, and click **Save**.

If you skip this, step 3 fails with "Access blocked: app has not completed the Google verification process".

## E. Create the OAuth client and download credentials.json

1. In **Google Auth Platform**, open **Clients**, then **Create client**.
2. **Application type:** **Desktop app**. Name: `Gmail MCP desktop`. Click **Create**.
3. In the window that appears, click **Download JSON**.
4. Rename the downloaded file to exactly `credentials.json` and move it to:

       /Users/maddex/CodingProjects/GmailMCP/credentials.json

`.gitignore` (step 1) already keeps this file out of git. Don't share it.

---

## Good to know

- **Testing mode logins expire after 7 days.** If you get an `invalid_grant`
  error later, delete `token.json` and sign in again. That's normal for personal projects.
- You will see a **"Google hasn't verified this app"** warning when you sign in.
  That's expected because you are the developer. Click **Continue**.

## Done when

`credentials.json` is in the GmailMCP folder. Tell Claude "next" for step 3.
