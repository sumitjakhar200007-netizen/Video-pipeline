# Automatic YouTube upload: one-time setup

About 15 minutes, free, works on a phone. In Chrome tap **⋮** and tick **Desktop site**, then turn the phone sideways.
Keep a private note open to hold the values you copy. Never paste them in chat.

After this, each finished video goes to its channel as **private** and GitHub emails you the links. Nobody else sees a
video until you make it public.

## 1. Make the Google project (once)
1. Sign in to the Google account that owns the channels and open https://console.cloud.google.com/auth/overview/personal .
   If it lists projects, pick **Create a new project**.
2. Application type: **Web application**. Under **Authorized redirect URIs** add exactly:
   `https://developers.google.com/oauthplayground`
3. Read and tick Google's terms and tap **Continue**. Copy the **Client ID** and **Client secret** to your note.
4. Open https://console.cloud.google.com/apis/library/youtube.googleapis.com , check the new project is selected at the
   top (usually `personal-mode-app`), and tap **Enable**.

## 2. Sign in (once for each channel)
1. Open [this ready-made page](https://developers.google.com/oauthplayground/#step1&scopes=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fyoutube.readonly%20https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fyoutube.upload&useDefaultOauthCred=checked&oauthEndpointSelect=Google&accessType=offline&prompt=consent&response_type=code).
   Everything is filled in except two boxes: paste the **Client ID** and **Client secret**, then tap **Close**.
2. Tap the blue **Authorize APIs** (under the long list), choose the **channel**, and allow both permissions.
3. Tap **Exchange authorization code for tokens** and copy the **Refresh token** (starts with `1//`) to your note, with
   the channel's name next to it.

For the second channel, do these three steps again and choose the other channel.

If Google shows `client_user_mismatch`, stop and tell Claude which channel it was.

## 3. Save them on GitHub
Open https://github.com/sumitjakhar200007-netizen/Video-pipeline/settings/secrets/actions , tap **New repository secret**
for each line, and paste the value with no spaces or quotes. This repo is public, but nobody can read its secrets.

| Name | Value |
|---|---|
| `YT_CLIENT_ID` | Client ID |
| `YT_CLIENT_SECRET` | Client secret |
| `YT_REFRESH_TOKEN_1` | Refresh token of **Kya Sach Me?** |
| `YT_REFRESH_TOKEN_2` | Refresh token of the second channel |

You can connect one channel now and the other later. Then delete the note.

## Each video
Open the links from the email, watch, and set **Visibility** to **Public** in Studio. If a long video came with it,
publish that first and set it as the Short's **Related video**; YouTube has no automatic way to do that.

## Which video goes where: `channels.json`
Channels are listed in order: the first uses token 1, the second token 2.
- `id`: the channel's own ID (`UC...`). A sign-in for any other channel is refused.
- `sources`: `myth`, `whatif`, `whatif_en`, `verdict-hi`, `verdict-en`. A kind that no channel lists is not uploaded.
- `videos`: `long`, `short`, or both.
- `privacy`, at the top: `private`. `public` would publish with nobody checking; passing the automatic checks does not
  mean a video is good.

To upload one run by hand: Actions > **Upload to YouTube** > **Run workflow**, with the number from the end of the making
run's address. Always private.

## If it stops working
- "refresh token is expired or revoked": redo step 2 for that channel and update its secret.
- "This Google sign-in is for channel ...": the two tokens are swapped, or the wrong channel was chosen in step 2.
- "has not been used in project ... or it is disabled": the API in step 1 is not enabled.
- "thumbnail not set (HTTP 403": verify your phone at https://www.youtube.com/verify .
- An upload failed half way: open the run and tap **Re-run jobs**. Videos already on the channel are skipped.

Why a "Personal" project: an ordinary one in Google's Testing state signs you out every 7 days. Personal ones don't
([Google's page](https://support.google.com/cloud/answer/15544987#personal-mode-onboarding)).
