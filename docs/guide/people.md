# People and roles

Two kinds of accounts sign in to Mail Safehouse:

- **Microsoft users** sign in with their Microsoft 365 account. Who can sign
  in, and with which role, is set in **Entra ID**.
- **Break-glass accounts** are local accounts for emergencies, when
  Microsoft sign-in is unavailable. They are managed under **Administration → Users**.

## Roles

| Role                 | Can                                                         |
|----------------------|-------------------------------------------------------------|
| **Administrator**    | Everything, including settings, users and branding.         |
| **Operator**         | Run and manage backup jobs.                                 |
| **Restore operator** | Browse, restore and export backed-up data.                  |
| **Auditor**          | Read-only access, including the audit log.                  |

Break-glass accounts are always Administrators.

## Add a Microsoft user

Setup creates an app registration called **Mail Safehouse – Sign-in** in
your tenant. Only people assigned to it can sign in; everyone else in the
tenant is refused.

1. In Mail Safehouse, open **Administration → Users** and choose **Add or change people in
   Entra ID**. This opens the Sign-in app's *Users and groups* page in the
   Microsoft Entra admin center.

   Or find it yourself: [entra.microsoft.com](https://entra.microsoft.com)
   → **Enterprise applications** → **Mail Safehouse – Sign-in** →
   **Users and groups**.
2. Choose **Add user/group**.
3. Under **Users**, pick the person.
4. Under **Select a role**, pick one of the roles above.
5. Choose **Assign**.

They can now use **Sign in with Microsoft** on the sign-in page. There is
no invitation: they appear on the **Users** page after their first sign-in.

Assigning a **group** instead of single users needs Microsoft Entra ID P1
or higher. On the free tier, assign people one by one.

You need to be a Global Administrator, an Application Administrator or a
Cloud Application Administrator (or an owner of the Sign-in app) to change
assignments.

## Change someone's role

On the same *Users and groups* page, select the person, choose **Edit
assignment**, pick the new role and choose **Assign**. Someone with several
roles gets the one with the most rights.

The new role applies the **next time they sign in**. To make it apply at
once, ask them to sign out and in again.

## Remove a Microsoft user

- **In Entra ID:** select the person on the *Users and groups* page and
  choose **Remove assignment**. They can no longer sign in. Sessions already
  open end when they expire.
- **In Mail Safehouse:** on the **Users** page, choose **Block**. They are
  signed out at once and cannot sign in again until you choose **Enable**,
  whatever their assignment in Entra ID says.

For someone leaving, do both.

## Break-glass accounts

```{figure} /images/users.webp
:alt: The Users page: break-glass accounts with status, recovery codes and last sign-in, and Microsoft users with their role
:figclass: screenshot

Break-glass accounts and Microsoft users.
```

On the **Users** page:

- **New break-glass admin** creates one, with a password and an
  authenticator app. Keep two, held by different people, with their
  passwords and recovery codes offline (a safe, or a password manager that
  does not depend on Microsoft 365).
- **Reset** sets a new authenticator, and optionally a new password, for
  someone who lost theirs.
- **Disable** signs the account out at once and stops it signing in, until
  you choose **Enable**.
