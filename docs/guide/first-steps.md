# First steps

After installing, open the address the installer printed. Two short parts
set everything up: a break-glass account, then the **setup wizard**. The
**Overview** page then shows a checklist of anything left to do.

## 1. Create the break-glass administrator

The first visit asks for the **setup token** the installer printed, then a
display name, a username, a password (14 characters or more) and an
authenticator app. You get **recovery codes** once: store them safely.

```{figure} /images/setup-account.webp
:alt: The first-run form: setup token, display name, username, password and its confirmation
:figclass: screenshot

The first visit creates the break-glass administrator.
```

```{figure} /images/setup-authenticator.webp
:alt: A QR code for the authenticator app, ten recovery codes, and a field for the code from the app
:figclass: screenshot

Scan the code, store the recovery codes, then enter a code from the app.
```

This account is for emergencies, when Microsoft 365 sign-in is unavailable.
Create a second one for another person later (see {doc}`people`).

Choose **Start the setup wizard** to go on.

## 2. The setup wizard

The wizard signs in to Microsoft 365 once, lets you make every choice, and
only then changes anything in your tenant. A progress bar at the top shows
where you are; **Back** and **Next** move between steps, and your choices
are saved as you go.

### Connect

Choose **Sign in to Microsoft 365**. You get a code to enter at
Microsoft's sign-in page, on this or any other device. Sign in as a
**Global Administrator** and accept the permissions shown.

```{figure} /images/wizard-sign-in.webp
:alt: The Connect step showing a sign-in code, a Copy code button and the Microsoft device login address
:figclass: screenshot

Enter the code at Microsoft's sign-in page.
```

The wizard then **only reads** your tenant and shows what it found: the
organization, its domains, the licenses in use, and any Mail Safehouse app
registrations from an earlier install (they are reused).

```{figure} /images/wizard-found.webp
:alt: What the wizard found: organization Contoso, its domain, the signed-in admin and the licenses in use, with a 30-minute countdown above
:figclass: screenshot

The wizard only reads the tenant until you apply.
```

If your tenant blocks device code sign-in with Conditional Access, exclude
the admin from that policy for a few minutes.

```{note}
The sign-in is kept for **30 minutes at most**, in the server's memory only.
A countdown shows the time left. If it runs out, sign in again: your
choices are kept. **Apply** needs at least 3 minutes left; once started, it
finishes even if the time runs out.
```

### What to back up

Tick the modules to back up: Exchange Online (mail, calendars, contacts,
tasks), OneDrive and Entra ID. The ones your licenses include are marked
**Suggested**, and each shows the permissions it needs. Modules you leave
unticked are turned off.

```{figure} /images/wizard-modules.webp
:alt: Entra ID, Exchange Online and OneDrive, each with a tick box, a description and its permissions; two are marked Suggested
:figclass: screenshot

Choose what to back up.
```

### Alerts

Choose how alert emails are sent, and who gets them (one address per line):

- **From a shared mailbox the wizard creates** (recommended).
- **Through your own mail relay (SMTP)**: enter its details afterwards under
  **Administration → Notifications**.
- **Set this up later**: failed backups still show in the web UI.

```{figure} /images/wizard-alerts.webp
:alt: Three ways to send alerts, with the shared mailbox chosen, and a box for who gets them
:figclass: screenshot

Choose how alerts are sent and who gets them.
```

### Who signs in

You are listed as **Administrator**. Search for other people by name or
email address, add them, and pick a role for each. See {doc}`people` for
what each role can do.

```{figure} /images/wizard-people.webp
:alt: People who can sign in: the admin as Admin, and Adele Vance as Restore operator, with a search box to add more
:figclass: screenshot

Add people and pick a role for each.
```

```{note}
In this version the wizard records the alert and people choices but does
not apply them yet. After the wizard, set up alerts under
**Administration → Notifications**, and give people their roles in Entra
ID as described in {doc}`people`. **Administration → Users** links straight
to the right place.
```

### Review and apply

Check the summary and the list of app registrations and permissions Apply
will create, then choose **Apply**. In about a minute, Mail Safehouse:

- creates its app registrations in Entra ID (no portal work needed):
  - **Backup**: reads what is backed up.
  - **Restore**: writes restored items back.
  - **Notifications**: sends alert emails.
  - **Sign-in**: Microsoft sign-in for this web UI, with you as
    Administrator;
- grants each one only the permissions the chosen modules need;
- turns on Microsoft sign-in;
- ends the Microsoft 365 sign-in session.

From here on, the wizard needs no Microsoft sign-in, so there is no time
limit. Choose **Next**.

```{figure} /images/wizard-review.webp
:alt: The review: organization, modules, alerts and people, then each app registration Apply creates with its permissions
:figclass: screenshot

Everything Apply will do, before it does it.
```

```{figure} /images/wizard-applying.webp
:alt: Setting up the tenant: a list of steps, four done, one in progress, the rest waiting
:figclass: screenshot

Apply's progress, step by step.
```

### Storage

Create the encrypted repository your backups go into. Choose a
**passphrase**: it encrypts every backup, and **if it is lost the backups
cannot be read**. **Generate a strong passphrase** makes one for you.

You then get the **recovery kit**: download it and keep it offline, away
from Microsoft 365 (a password manager that does not depend on it, or
printed in a safe). You cannot go on until you confirm it is stored.

By default backups go in the Docker volume `mailsafehouse_backup-repo`
(under `/var/lib/docker/volumes/`). To use another disk, see
{doc}`maintenance`.

To use a repository from an earlier server instead (a new server, or
disaster recovery), choose **Connect an existing repository** and enter the
passphrase from its recovery kit.

```{figure} /images/wizard-storage.webp
:alt: Set up backup storage: create a new repository or connect an existing one, with name, folder and passphrase fields
:figclass: screenshot

The repository and its passphrase.
```

### First backup

Name the job and choose the time it runs every day, in the server's time
zone. It backs up everything in the modules you chose. Leave **Run the
first backup now** ticked to start straight away.

```{figure} /images/wizard-job.webp
:alt: Create the first backup job: name, daily time, repository, and a ticked box to run it now
:figclass: screenshot

The first backup job.
```

The first run copies everything and can take a while; later runs store only
what is new or changed. Follow it from the bell at the top, or under
**Jobs**.

If you leave the wizard part-way, the **Overview** checklist links to
whatever is left. Before Apply, its first item opens the wizard again,
with your choices kept.

## 3. What is left

```{figure} /images/overview.webp
:alt: The Overview page: a Getting started checklist with most items done, and system details below
:figclass: screenshot

The Overview checklist after the wizard.
```

The **Overview** checklist shows what remains, typically:

- **A second break-glass administrator**, held by another person
  (**Administration → Users**).
- **Alerts** (**Administration → Notifications**): who gets an email when a
  backup fails or a security-relevant setting changes in Entra ID.
- **Retention** (**Administration → Retention**): how long backups are kept
  (for example 7 years). Anything still in Microsoft 365 is always kept;
  holds keep a mailbox's backups regardless.
- **More people** who can sign in: see {doc}`people`.

Later changes have their own pages: **Modules** to turn modules on or off
(turning one on asks you to run **Update permissions** under
**Administration → Microsoft 365 tenant**), **Jobs** to change what is
backed up and when, and **Administration → Backup storage** for more
repositories.

Next: {doc}`backup-restore`.
