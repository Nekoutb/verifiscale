# VeriFiscale — Deployment

This guide installs VeriFiscale on one server, keeps it up to date, backs it up,
and moves the data of the legacy VerifiScale app into it.

All commands run on the server, in the folder of the repository, unless said otherwise.
`dc` below is short for `docker compose -f docker-compose.prod.yml`. You can define it:

```bash
alias dc='docker compose -f docker-compose.prod.yml'
```

## 1. What runs

| Container | Role | Reachable from the Internet |
|---|---|---|
| `caddy` | Reverse proxy. Gets and renews the HTTPS certificate by itself. | Yes: ports 80 and 443 |
| `odoo` | Odoo 19 Community with the VeriFiscale module, in multi-process mode. | No |
| `db` | PostgreSQL 16. | No |

Data lives in Docker volumes. They survive a restart and a rebuild.

| Volume | Content |
|---|---|
| `verifiscale-prod_pgdata` | The database. |
| `verifiscale-prod_odoo-data` | The filestore: uploaded files and attachments. |
| `verifiscale-prod_caddy-data` | The HTTPS certificates. |

The three images are pinned by digest. A rebuild gives the same software.

## 2. Files

| File | Role |
|---|---|
| `docker-compose.prod.yml` | The production stack. |
| `docker/Dockerfile.prod` | The Odoo image: pinned Odoo 19, Python extras, the module. |
| `docker/odoo.prod.conf` | Odoo settings: workers, limits, proxy mode. No secret. |
| `docker/Caddyfile` | The reverse proxy: HTTPS, websocket route, upload size. |
| `.env` | Secrets and names. You create it. It is never committed. |
| `scripts/deploy.sh` | Upgrade: pull, build, backup, module upgrade, restart. |
| `scripts/backup.sh`, `scripts/backup.ps1` | Backup: database dump and filestore archive. |
| `scripts/legacy_export.py` | Export of the legacy app (section 8). |

## 3. Prerequisites

**Server**

- Linux, 64-bit (Ubuntu Server 24.04 LTS is a good choice).
- Minimum: 2 CPU cores, 4 GB of memory, 40 GB of SSD.
- Advised for ledgers of several hundred thousand lines: 4 cores, 8 GB.
- Disk for backups, on another disk or another machine.
- Docker Engine 24 or later with the Compose plugin 2.24 or later. Git.

**Network**

- A domain name, for example `verifiscale.example.cm`.
- A DNS `A` record from this name to the public IP address of the server.
- Ports 80 and 443 open to the Internet. Port 80 is needed for the certificate.
- An SMTP account to send emails. Invitations of users need it.

**People**

- One person with SSH access to the server.
- The email address of the first administrator.

## 4. First install

1. Get the code. The Odoo module is on the branch `odoo-19`.

   ```bash
   sudo mkdir -p /opt/verifiscale && sudo chown "$USER" /opt/verifiscale
   git clone --branch odoo-19 <repository URL> /opt/verifiscale
   cd /opt/verifiscale
   ```

2. Create `.env`. Only the owner may read it.

   ```bash
   cp .env.example .env
   chmod 600 .env
   ```

   Set these values in `.env`. Use a different long random value for each password
   (`openssl rand -base64 32` gives one). Do not use quotes or spaces.

   | Key | Value |
   |---|---|
   | `POSTGRES_USER` | `odoo` |
   | `POSTGRES_PASSWORD` | Password of the database user. |
   | `ODOO_DB` | `verifiscale` |
   | `ODOO_ADMIN_PASSWD` | Odoo master password. |
   | `DOMAIN` | The domain name, without `https://`. |
   | `ACME_EMAIL` | Contact address for the certificate. |
   | `ODOO_WORKERS` | `4` for 2 cores, `9` for 4 cores (2 × cores + 1). |
   | `BACKUP_DIR` | Folder of the backups, outside the repository. |
   | `BACKUP_KEEP_DAYS` | Days to keep backups. `0` keeps all of them. |

   The other keys of `.env.example` are for development. Remove them.

3. Check the files.

   ```bash
   dc config --quiet
   dc run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile
   ```

   The first command prints nothing when all is right.
   The second one ends with `Valid configuration`.

4. Build the image.

   ```bash
   dc build
   ```

5. Create the database. This installs VeriFiscale and French.

   ```bash
   dc up -d --wait db
   dc run --rm odoo odoo -i verifiscale,web_responsive --load-language=fr_FR \
       --stop-after-init --no-http --workers=0
   ```

   The command ends by itself. The log must show no line with `ERROR`.

6. Set up the first administrator **before** the site goes online (section 5).

7. Start everything.

   ```bash
   dc up -d
   dc ps
   ```

   `db` and `odoo` must show `healthy` after one minute.
   Open `https://<DOMAIN>`. The first certificate takes a few seconds.

8. In Odoo, as the first administrator:

   - *Settings > Technical > Outgoing Mail Servers*: add the SMTP account. Test it.
   - *VeriFiscale > Configuration > Brigades*: create the brigades.
   - *VeriFiscale > Configuration > Invite a User*: invite each colleague with a role.

9. Schedule the backup (section 7) and go through the security checklist (section 9).

## 5. The database and the first VeriFiscale administrator

There is one database. Its name is `ODOO_DB` in `.env`.
The database manager of Odoo is disabled. A database is created (step 5 above) and
restored (section 7) from the command line only.

A new database has one user, `admin`, with the password `admin`.
This user is an Odoo system administrator and a VeriFiscale administrator.
Change its login and password at once, while the proxy is still stopped:

```bash
dc run --rm odoo odoo shell --no-http --workers=0
```

Type these lines in the shell. Use your own name, email, company name and domain.
`getpass` asks for the password without showing it.

```python
import getpass
admin = env.ref("base.user_admin")
admin.write({
    "name": "Prénom Nom",
    "login": "prenom.nom@example.cm",
    "email": "prenom.nom@example.cm",
    "password": getpass.getpass(),
})
company = env.company
company.write({"name": "Nom de l'administration", "country_id": env.ref("base.cm").id})
xaf = env.ref("base.XAF")
xaf.active = True
company.currency_id = xaf
env["ir.config_parameter"].set_param("web.base.url", "https://verifiscale.example.cm")
env["ir.config_parameter"].set_param("web.base.url.freeze", "True")
env.cr.commit()
exit()
```

Keep this account for technical settings.
Create a personal account for each person with *Invite a User*.
The person receives an email with a link and chooses a password. No password is sent.

The roles are Auditor, Supervisor, Brigade Chief and Administrator.
A VeriFiscale administrator is not an Odoo system administrator.
Only a system administrator sees the technical settings and the AI key.

To work with several companies, create them in *Settings > Companies*.
Each company sees its own taxpayers and cases only.

## 6. Upgrade

```bash
bash scripts/deploy.sh
```

The script does this, in order:

1. `git pull` of the current branch.
2. Check of the configuration and build of the image.
3. Backup (`scripts/backup.sh`).
4. Stop of Odoo, then upgrade of the module (`-u verifiscale`).
5. Restart, and wait until Odoo answers.

Users cannot work during steps 4 and 5. It takes a few minutes. Do it outside office hours.

Options: `--no-pull` when the code is already in place, `--no-backup` to skip the backup.

If the upgrade fails, the script stops and Odoo stays stopped. The message gives the
version of the code before the run.

**Rollback**

1. Put the old code back: `git checkout <commit before the run>`.
2. Build it: `dc build`.
3. Restore the backup made by the script (section 7, restore).
4. Start: `dc up -d`.

**Changing the pinned images.** The digests are in `docker/Dockerfile.prod` (Odoo) and
`docker-compose.prod.yml` (PostgreSQL, Caddy). To take a newer build, read its digest with
`docker buildx imagetools inspect odoo:19.0`, run the tests on it, change the digest,
then run `scripts/deploy.sh`. Stay on PostgreSQL 16: a major version needs a dump and a restore.

## 7. Backup and restore

### Backup

```bash
bash scripts/backup.sh
```

On a Windows host, use `./scripts/backup.ps1`. It gives the same files.

Each run creates a dated folder in `BACKUP_DIR`:

| File | Content |
|---|---|
| `db.dump` | The database (`pg_dump`, custom format). |
| `filestore.tar.gz` | The uploaded files and attachments. |
| `SHA256SUMS` | Checksums of both files. |

Both files are needed. One without the other is not a backup.
The script checks that both archives can be read.
Backups older than `BACKUP_KEEP_DAYS` are deleted, if this value is set.

Run it every night with cron:

```cron
30 1 * * * cd /opt/verifiscale && bash scripts/backup.sh >> /var/log/verifiscale-backup.log 2>&1
```

Copy the folders to another machine every day. A backup on the same disk is lost with the disk.
A backup holds all the data, and the AI key if there is one. Protect it like the server.
The `.env` file is not in the backup. Keep a copy of it in a password safe.

### Restore

Do a test restore on another machine at least twice a year.

The steps below keep the current database under another name. Nothing is deleted.
Replace `<backup>` by the folder of the backup. The database name here is `verifiscale`.

```bash
# 1. Check the files.
(cd <backup> && sha256sum -c SHA256SUMS)

# 2. Stop Odoo. The database stays up.
dc stop odoo

# 3. Set the current database and files aside.
dc exec -T db sh -c 'psql -U "$POSTGRES_USER" -d postgres \
    -c "ALTER DATABASE verifiscale RENAME TO verifiscale_before_restore"'
dc run --rm --no-deps -T --entrypoint sh odoo -c \
    'mv /var/lib/odoo/filestore/verifiscale /var/lib/odoo/filestore/verifiscale_before_restore'

# 4. Restore the database.
dc exec -T db sh -c 'createdb -U "$POSTGRES_USER" verifiscale'
dc exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d verifiscale --no-owner' < <backup>/db.dump

# 5. Restore the files.
dc run --rm --no-deps -T --entrypoint sh odoo -c 'tar -C /var/lib/odoo -xzf -' \
    < <backup>/filestore.tar.gz

# 6. Start and check.
dc up -d
```

On a new server, do steps 1 to 4 of the first install, start the database
(`dc up -d --wait db`), then do steps 4 to 6 above. Skip step 3: there is nothing to set aside.

When the restored site is checked, remove what was set aside:

```bash
dc exec -T db sh -c 'dropdb -U "$POSTGRES_USER" verifiscale_before_restore'
dc run --rm --no-deps -T --entrypoint sh odoo -c \
    'rm -r /var/lib/odoo/filestore/verifiscale_before_restore'
```

## 8. Migration from the legacy app

The legacy app is the previous VerifiScale (web app with its own PostgreSQL database).
The migration has two steps. Both can be run again.

- **Export**, on the legacy server: `scripts/legacy_export.py` writes one archive.
  It only reads the legacy database.
- **Import**, in Odoo: *VeriFiscale > Configuration > Import Legacy Data*.
  Only a VeriFiscale administrator sees this menu.

### What is migrated

| Legacy data | In Odoo |
|---|---|
| Organisations | One company each. You choose the company. |
| Brigades | Brigades of the company. |
| Users | Matched by email to Odoo users. Not created, unless you tick the box. |
| Taxpayers | Taxpayers. The NIU must be valid. |
| Audit cases | Cases: reference, type, status, years, LPF dates, brigade, auditor. |
| Uploaded files | Datasets, with the original file. |
| Trial balance and general ledger lines | Lines of the dataset in use for each year. |
| Fixed-asset register | Read again from the file, when its columns are recognised. |
| Monthly returns, payment proofs | Tax returns and payment proofs. |
| Supplier invoices read by the app | Supplier invoices. |
| Registers of donees and insurers, BEAC rate | The same registers. |
| Verdicts of the auditors on donations, insurance, shareholder interest, small equipment, cash payments | Overrides on the IS analysis lines. Their reason starts with `[Legacy]`. |
| Other data of these analyses, supporting documents | Attachments of the case (`legacy_data.json` and the files). |

Not migrated:

- **Control runs and findings.** Run the controls again in Odoo. The rules are the ones of Odoo.
- **Passwords.** Each user chooses a new one from the invitation email.
- **The audit trail of the legacy app.** It stays in the archive. Keep the archive.
- **Lines of bank statements, sub-ledgers and aged balances.** The legacy app did not
  store them. The file is migrated. Import it again in Odoo to load its lines.

The result page of the import lists every item that could not be mapped, with the reason.

### Before the migration

1. Odoo is installed (section 4) and backed up.
2. Create one company per legacy organisation, if there are several.
   The administrator who runs the import must have access to each of them.
3. Create or invite the auditors in Odoo with the **same email** as in the legacy app.
   The import then assigns their cases to them. Or tick *Invite the Users Not Found*
   in the wizard: the outgoing mail server must work first.

### Step 1: export

The archive holds confidential tax data. Move it with `scp`. Do not email it.

On the legacy server, in the folder of the legacy app. Its `api` container already
knows the database and the folder of the files:

```bash
docker compose -f docker-compose.prod.yml cp legacy_export.py api:/tmp/legacy_export.py
docker compose -f docker-compose.prod.yml exec api \
    python /tmp/legacy_export.py --output /tmp/legacy_export.zip
docker compose -f docker-compose.prod.yml cp api:/tmp/legacy_export.zip ./legacy_export.zip
```

From another machine that reaches the legacy database, set the address in the environment
and run the script with Python 3.9 or later and `psycopg2`:

```bash
export LEGACY_DATABASE_URL='postgresql://<user>:<password>@<host>:5432/<database>'
export LEGACY_STORAGE_DIR=/path/to/the/uploaded/files
python3 scripts/legacy_export.py --output legacy_export.zip
```

The script prints the number of rows per table and the number of files.
Files that are missing in the legacy storage are listed in the archive. The import reports them.
Without `LEGACY_STORAGE_DIR` the files are left out: the data is still migrated.
`python3 scripts/legacy_export.py --help` shows the options (object storage, file size limit).

### Step 2: import

Make a backup first: `bash scripts/backup.sh`.

**In the browser** (archive up to about 100 MB):

1. *VeriFiscale > Configuration > Import Legacy Data*.
2. Choose the archive. Click *Read Archive*. Nothing is imported yet.
3. For each organisation, choose the target company. Untick the ones to leave out.
4. Options:
   - *Update Records Already Imported*: on a new run, records take the values of the archive.
   - *Invite the Users Not Found*: users without an Odoo account are invited by email.
5. Click *Import*. Read the result. Copy it into the migration report.

**From the command line** (large archive). All organisations go to one company:

```bash
dc run --rm -v /path/to/legacy_export.zip:/tmp/legacy_export.zip:ro \
    odoo odoo shell --no-http --workers=0
```

```python
admin = env["res.users"].search([("login", "=", "prenom.nom@example.cm")])
company = env["res.company"].search([("name", "=", "Nom de l'administration")])
wizard = env["verifiscale.legacy.import.wizard"].with_user(admin)._import_from_path(
    "/tmp/legacy_export.zip", company=company
)
print(wizard.result_text)
env.cr.commit()
exit()
```

The archive file must be readable by all users of the server during the import (`chmod 644`).
The import needs free memory of about three times the size of the archive.
If the server has less, export with `--max-file-mb` to leave out the largest files.

The import is one transaction. If it stops on an error, nothing is imported.
One entry is written in the VeriFiscale audit log for each company.

### Step 3: checks

1. Read the list *Not mapped* in the result. Typical items:
   - A taxpayer with an invalid NIU: correct it in the legacy app, export and import again.
   - A case without auditor: the email has no Odoo user. Invite the user and import again,
     or assign the case by hand.
   - A file that failed: import it again in *Audit > Import a File*.
   - A verdict that matches no line: read its reason in the list and enter it by hand.
2. Compare the counts with the legacy app: taxpayers, cases per status, datasets.
3. Open three cases. Compare the trial balance totals, the number of ledger lines,
   the returns and the payments with the legacy app.
4. Open the IS analyses of these cases. The legacy verdicts show as overrides.
5. Run the controls on the active cases. Compare the findings with the last legacy report.

After a correction, run the export and the import again.
Records already imported are updated or skipped. They are never created twice.
Ledger lines are loaded once: a dataset already imported keeps its lines.
A verdict changed in Odoo after the first import is kept.
Once the users work in Odoo, untick *Update Records Already Imported* for any new run:
the run then only adds what is missing and changes nothing else.

### Switchover plan

**Rehearsal, one week before.** Export from the legacy production. It is read-only and
needs no downtime. Import into a test database. Do the checks. Fix the data in the legacy
app. Note how long each step takes.

**The day of the switch**

1. Tell the users. Nobody works in either app during the switch.
2. Freeze the legacy app. On the legacy server, stop the entry points and keep the
   database and the API up for the export:

   ```bash
   docker compose -f docker-compose.prod.yml stop nginx web
   ```

3. Back up Odoo: `bash scripts/backup.sh`.
4. Run the final export, then the final import, then the checks.
5. A person in charge signs off the checks.
6. Give the Odoo address to the users. Send the invitations.

**Rollback.** The export does not change the legacy app. Until the sign-off, going back is:

```bash
docker compose -f docker-compose.prod.yml start web nginx
```

Restore the Odoo backup of step 3 if the import must be undone.

**After the switch.** Keep the legacy app stopped but intact for a period agreed in advance
(two weeks, for example). Work done in Odoo after the switch does not go back to the
legacy app: after this period, going back is no longer an option. Then keep a dump of the
legacy database, its files and the export archive in the archives, and remove the legacy server.

## 9. Security checklist

- [ ] `.env` is readable by its owner only (`chmod 600`). It is in no backup of the code and in no email.
- [ ] `POSTGRES_PASSWORD` and `ODOO_ADMIN_PASSWD` are long, random and different.
- [ ] The password of the first administrator was changed before the first start (section 5).
- [ ] Administrators use two-factor authentication (*My Profile > Account Security*).
- [ ] The site answers in HTTPS only. `http://` redirects to `https://`.
- [ ] The firewall opens ports 80, 443 and SSH only. PostgreSQL and Odoo publish no port.
- [ ] SSH uses keys. Password login is disabled.
- [ ] `https://<DOMAIN>/web/database/manager` gives an error page: the manager is disabled.
- [ ] Each person has a personal account with the lowest role that fits.
- [ ] The nightly backup runs. A copy leaves the server. A restore was tested.
- [ ] The system gets its security updates. Docker too.
- [ ] The optional AI reading is off, unless the owner of the data agreed to it. When it is on,
      documents are sent to the AI provider. The API key is entered by an Odoo system
      administrator in *Settings > VeriFiscale*. It is stored in the database, never in a file.
- [ ] The legacy export archive is stored in one safe place. The other copies are deleted.

## 10. Daily operations

| Need | Command |
|---|---|
| State of the containers | `dc ps` |
| Logs of Odoo | `dc logs --tail 200 -f odoo` |
| Logs of the proxy | `dc logs --tail 200 caddy` |
| Restart Odoo | `dc restart odoo` |
| Stop everything | `dc down` (the volumes stay) |
| Odoo shell | `dc run --rm odoo odoo shell --no-http --workers=0` |
| Check the proxy file | `dc run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile` |

Never run `dc down -v`: the option `-v` deletes the volumes, so the database and the files.

**Workers.** Change `ODOO_WORKERS` in `.env`, then `dc up -d`. The rule is 2 × cores + 1,
within the memory: count about 1 GB for 3 workers.

**Long requests.** A request may run 30 minutes (`limit_time_real` in `docker/odoo.prod.conf`).
An upload may weigh 1 GB (`docker/Caddyfile`).
