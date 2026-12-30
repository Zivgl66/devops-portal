# Email (SES) and Jira Data Center

Both are optional. Without them the portal still works: the bell shows every notification, and
the Jira card stays hidden.

## Email

Requests never send mail themselves. Every notification it writes also queues an email in the
`email_outbox` table, in the same transaction as the change. The **background
jobs** (a loop inside the api pods; or `python -m app.worker`, the `worker` Deployment, with
`api.backgroundJobs.mode: separate`) send the queue every few seconds.

An email that fails is tried again after 2, 4, 8, 16 and 32 minutes and then every hour, for three
days. After half an hour of failures the admins get a notification in the bell. **Integrations →
Email** lists what hasn't gone out and why; **Try again now** there also picks up emails the portal
had given up on.

| `PORTAL_EMAIL_BACKEND` | What happens |
|---|---|
| `log` (default) | Nothing is sent; the api logs each email. Safe default for new installs. |
| `smtp` | `PORTAL_SMTP_HOST` / `_PORT` / `_STARTTLS` / `_USERNAME` / `_PASSWORD`. Local dev uses Mailpit. |
| `ses` | Amazon SES v2 `SendEmail`, in `PORTAL_AWS_REGION`. |

### Turning on SES

1. In SES (the region in `PORTAL_AWS_REGION`), **verify the sender**: the domain (DKIM records)
   or at least the address in `PORTAL_EMAIL_FROM`.
2. **Leave the SES sandbox** (request production access). In the sandbox SES only delivers to
   verified addresses.
3. Give the api pods (or the worker) an AWS identity allowed to `ses:SendEmail` on that identity:
   - on EKS, IRSA or Pod Identity on the chart's ServiceAccount
     (`serviceAccount.annotations`);
   - on-prem, `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` in the existing Secret, or IAM
     Roles Anywhere.

   ```json
   { "Effect": "Allow", "Action": "ses:SendEmail",
     "Resource": "arn:aws:ses:<region>:<account>:identity/<your-domain>" }
   ```
4. Set `PORTAL_EMAIL_BACKEND=ses` and `PORTAL_EMAIL_FROM="DevOps Portal <devops-portal@your-domain>"`.
5. Optional: `PORTAL_NOTIFY_TEAM_EMAIL=devops-team@your-domain` sends new-ticket mail once to a
   shared list instead of to each team member.

The SES code path is covered by tests with botocore's Stubber (`api/tests/test_worker.py`), but it
has **not been run against a real SES account**. Check the first emails after switching it on.

People choose which categories they get by email under **Settings**. The bell always gets everything.

## Jira Data Center (self-hosted)

The portal talks to Jira's REST API v2 with a **personal access token** (PAT) of a service account.

1. Create a service account in Jira (e.g. `svc-devops-portal`) with **Browse projects** and
   **Create issues** in the projects you'll use.
2. As that account: *Profile → Personal Access Tokens → Create token*. Store it in the existing
   Secret as `PORTAL_JIRA_TOKEN`.
3. Set:

   | Setting | Example |
   |---|---|
   | `PORTAL_JIRA_BASE_URL` | `https://jira.example.internal` (as the API pods reach it) |
   | `PORTAL_JIRA_BROWSE_URL` | only if browsers use a different address than the pods |
   | `PORTAL_JIRA_DEFAULT_PROJECT` | `OPS` |
   | `PORTAL_JIRA_DEFAULT_ISSUE_TYPE` | `Task` (the default) |

   Admins can set a different project and issue type for each ticket type, on the ticket
   type's page.
4. Make sure the api pods can reach Jira over the network, and trust its TLS
   certificate if it's issued by an internal CA.

What it does:

- **Create issue** (DevOps team only, on the ticket page) makes an issue titled
  `[OPS-1042] <ticket title>`, with the description, the form answers, and a link back to the
  portal.
- **Link existing** accepts a key (`PLAT-12`) or a browse URL.
- The background jobs re-read each linked issue every `PORTAL_JIRA_SYNC_MINUTES` (5) while the ticket
  is open, and for 7 days after. Status changes appear on the ticket's timeline (team only).
  **Refresh** on the card does it immediately.

Local dev uses a fake Jira (`api/scripts/fake_jira.py`: compose on :8031, kind on :3042) that
answers the same API calls. Its `/browse/<KEY>` page lets you move an issue between statuses.
