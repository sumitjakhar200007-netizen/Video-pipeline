# Automatic YouTube upload: one-time setup (about 10 minutes, free)

This lets GitHub put each finished video on the Kya Sach Me? channel as **private**, for you to check. Use a computer
browser signed in to the Google account that made the channel.

It uses Google's **Personal** project type, made for apps only you use: no "unverified app" warning, and the sign-in
does not die after 7 days ([Google's page](https://support.google.com/cloud/answer/15544987#personal-mode-onboarding)).
An older project cannot be switched to it, so this makes a new one.

This repo is public, but GitHub secrets stay hidden: nobody can read them, and they are not given to pull requests
from strangers.

## 1. Make the project and client
1. Open https://console.cloud.google.com/auth/overview/personal . If it lists projects, pick **Create a new project**.
2. Application type **Web application**. Under **Authorized redirect URIs** add exactly:
   `https://developers.google.com/oauthplayground`
3. Read and tick Google's terms, click **Continue**, and copy the **Client ID** and **Client secret** somewhere private.
   Google may show the full secret only once.

## 2. Turn on the YouTube API
Check the new project is selected at the top (its default name is `personal-mode-app`), then open
https://console.cloud.google.com/apis/library/youtube.googleapis.com and click **Enable**.

## 3. Get the refresh token
1. Open https://developers.google.com/oauthplayground and click the gear icon (top right). Tick **Use your own OAuth
   credentials**, paste the Client ID and Client secret, leave **Access type** on *Offline*, and close it.
   Don't reload the page after this: it forgets these settings.
2. In the left box "Input your own scopes" paste this one line and click **Authorize APIs**:
   `https://www.googleapis.com/auth/youtube.readonly https://www.googleapis.com/auth/youtube.upload`
3. Sign in, choose the **Kya Sach Me?** channel if Google asks, and allow both permissions.
4. Click **Exchange authorization code for tokens**. Copy the **Refresh token** (starts with `1//`), not the access
   token (starts with `ya29.`).

If Google shows `client_user_mismatch`, you signed in with a different account from the one that made the project in
step 1. If it is the right account, stop and tell Claude: the channel may be a Brand Account, which Google's page does
not cover.

## 4. Save them on GitHub
Open https://github.com/sumitjakhar200007-netizen/Video-pipeline/settings/secrets/actions and click **New repository
secret** three times (no spaces or quotes). Never paste them in chat.

| Name | Value |
|---|---|
| `YT_CLIENT_ID` | Client ID from step 1 |
| `YT_CLIENT_SECRET` | Client secret from step 1 |
| `YT_REFRESH_TOKEN` | Refresh token from step 3 |

## 5. Turn on automatic upload
On https://github.com/sumitjakhar200007-netizen/Video-pipeline/settings/variables/actions click **New repository
variable**: name `YT_UPLOAD`, value `private`.

| `YT_UPLOAD` | What happens after each finished video |
|---|---|
| `private` | It goes to YouTube as private and you get a GitHub email with the links. You make it public. |
| `public` | It is published straight away. Nobody checks it first, and passing the automatic checks does not mean the video is good. |
| not set | Nothing is uploaded. |

## Your check, each video
Open the links from the email, watch, and set **Visibility** to **Public** in Studio (long video first).
In the Short's settings set **Related video** to the long video; YouTube has no automatic way to do that.
The pinned comment, end screen and A/B test are also by hand; `upload_details.txt` in the run's download has the steps.

To upload one run yourself (within 14 days of the run): Actions > **Upload to YouTube** > **Run workflow**, and paste the
number from the end of that Make video run's address.

## If it stops working
- "refresh token is expired or revoked": you removed its access in your Google account, changed something in the
  project, or it was unused for 6 months. Redo step 3 and update `YT_REFRESH_TOKEN`.
- "may not upload and read the channel": a permission is missing. Redo step 3 and allow both.
- "has not been used in project ... or it is disabled": the API from step 2 is off.
- "thumbnail not set (HTTP 403": verify your phone at https://www.youtube.com/verify .
- An upload that failed half way: open the run and click **Re-run jobs**. Videos already on the channel are skipped.
