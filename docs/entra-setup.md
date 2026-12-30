# Entra ID setup

The portal uses **one app registration** for both the web app (SPA sign-in) and the API (the
token's audience). Roles come from **App Roles** assigned in Entra. Anyone without one is a
plain **User**.

You need permission to create app registrations. Steps 6 and 7 usually need a tenant admin.

## 1. Register the app

Entra admin center → **Identity → Applications → App registrations → New registration**

- **Name:** `DevOps Portal`
- **Supported account types:** *Accounts in this organizational directory only* (single tenant)
- **Redirect URI:** platform **Single-page application (SPA)**, `http://localhost:3030/`

Then, under **Authentication**, add the other SPA redirect URIs you'll use:

| Where | Redirect URI |
|---|---|
| docker compose | `http://localhost:3030/` |
| `npm run dev` | `http://localhost:5173/` |
| Production | `https://<your portal host>/` |

The trailing slash matters: the SPA sends exactly `<origin>/`.

## 2. Expose an API

**Expose an API**:

1. **Application ID URI → Add**, and accept the default `api://<client-id>`.
2. **Add a scope**:
   - Scope name: `access_as_user`
   - Who can consent: *Admins and users*
   - Admin consent display name: `Access DevOps Portal as the signed-in user`
   - State: Enabled

## 3. Use v2 access tokens

**Manifest** → set `"requestedAccessTokenVersion": 2` (in older manifest views it's
`"accessTokenAcceptedVersion": 2`) → Save.

The API accepts v1 tokens too, but v2 is the expected setup.

## 4. Create the App Roles

**App roles → Create app role**, twice:

| Display name | Allowed member types | Value | Description |
|---|---|---|---|
| Admin | Users/Groups | `Admin` | Manages forms, settings and users in the portal |
| Contributor | Users/Groups | `Contributor` | DevOps team member: works tickets, sees the dashboard |

The **Value** must match `PORTAL_ROLE_ADMIN` / `PORTAL_ROLE_CONTRIBUTOR` (defaults: `Admin`,
`Contributor`).

## 5. Let the SPA call the API

**API permissions → Add a permission → My APIs → DevOps Portal → Delegated → `access_as_user`**
→ Add. Keep the default Microsoft Graph `User.Read`.

## 6. Grant admin consent (recommended)

On the same page, **Grant admin consent for <tenant>**. Without it, each user sees a consent prompt
the first time they sign in.

## 7. Assign roles

Entra admin center → **Enterprise applications → DevOps Portal → Users and groups → Add
user/group**:

- the DevOps team group → **Contributor**
- the portal admins → **Admin**

Assigning *groups* needs Entra ID P1 or higher. Without it, assign people one by one.

Under **Properties**, leave **Assignment required?** set to **No**, so every employee can sign in
(as a User). Set it to Yes only if you want to restrict who can open tickets.

Role changes take effect the next time the person signs in, when they get a fresh token.

## 8. Configure the portal

Copy from **Overview**: *Directory (tenant) ID* and *Application (client) ID*. In `.env`:

```env
PORTAL_AUTH_MODE=entra
PORTAL_ENTRA_TENANT_ID=<tenant id>
PORTAL_ENTRA_CLIENT_ID=<client id>
```

Restart: `docker compose up -d api`. The sign-in page now shows **Sign in with your company
account**.

## 9. Teams from the directory (optional)

Users see their own tickets and their team's. A user's team is their Entra **department**,
read from Microsoft Graph at sign-in and refreshed once a day. To turn this on:

1. **API permissions → Add a permission → Microsoft Graph → Application permissions →
   `User.Read.All`** → Add, then **Grant admin consent**.
2. **Certificates & secrets → New client secret**, and copy the value.
3. Set `PORTAL_GRAPH_CLIENT_SECRET=<the secret>` (in Kubernetes, put it in the existing Secret).

Without it, admins set teams by hand under **Users & teams**. A team picked by hand always wins
over the directory, until it's switched back to "From directory".

Teams can be renamed and merged on the same page. A team keeps its departments when it's renamed
and passes them on when it's merged, so people stay with their team after the next sign-in.

## Troubleshooting

| Symptom | Cause |
|---|---|
| `AADSTS50011` redirect URI mismatch | The page's origin + `/` isn't in the SPA redirect URIs (step 1) |
| `AADSTS65001` consent required | Grant admin consent (step 6) or let the user consent |
| API answers 401 `invalid token: Invalid audience` | Token is for another app. Check `PORTAL_ENTRA_CLIENT_ID` and step 3 |
| API answers 401 `token lacks the access_as_user scope` | The scope in step 2 isn't named `access_as_user` |
| Signed in but shown as User | No role assigned (step 7), or they haven't signed in again since |
