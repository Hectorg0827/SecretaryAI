# QuickBooks Desktop helper (`SecretaryAIConnector`)

QuickBooks Desktop has no cloud API, so a small helper program runs on the
Windows computer that holds the company file. It reads QuickBooks through
Conductor and answers Lion BI's requests. Lola then works the same way as with
QuickBooks Online: the backend reads both through `UnifiedDataAdapter`.

Status: built and bundled into the **Windows** installer only. It is **not
code-signed yet**, so Windows SmartScreen may warn. The cloud side stays off
until `LOCAL_CONNECTOR_ENABLED=true` is set (step 0A.1 of the launch plan).

## For the owner: connect from the Lion BI app (easiest)

You must be an **owner or manager**, on the Windows computer that runs
QuickBooks Desktop, with Lion BI installed.

1. Open the Lion BI desktop app and sign in.
2. Click **Connect QuickBooks Desktop**.
3. A setup page opens in your browser. Download the .QWC file, open it, and
   click **Yes, always allow access** in QuickBooks.
4. Wait until the app says **Connected**.

The first time, the app gets a one-time code from Lion BI and gives it to the
helper, which uses it to register. The code works once, expires after 10
minutes, and is never shown on screen. If it expires, click the button again.

## For the owner: manual install and run (fallback)

1. Install Lion BI on the Windows computer that runs QuickBooks Desktop
   (the normal `*_x64-setup.exe`). The helper is installed with it, in the
   app's install folder under `resources\SecretaryAIConnector.exe`.
2. In the web app, open **Connectors** in the left menu and click
   **Rotate Install Secret**. Click **Copy secret**. The page does not show
   your company ID yet; ask support for it.
3. Open **PowerShell** on that computer and run (replace the three values):

   ```powershell
   $env:SECRETARY_CLOUD_URL = "https://<your Lion BI API address>"
   $env:SECRETARY_COMPANY_ID = "<company ID from step 2>"
   $env:SECRETARY_INSTALL_SECRET = "<install secret from step 2>"
   & "$env:LOCALAPPDATA\Programs\SecretaryAI\resources\SecretaryAIConnector.exe"
   ```

   The first run registers the helper and saves its own token in
   `%APPDATA%\SecretaryAI\connector_state.json`. Later runs need only the
   first two values.
4. Leave the window open. In the web app, the **Connectors** page shows
   the helper as connected within about a minute.
5. If something fails, send support the log file
   `%APPDATA%\SecretaryAI\connector.log`.

To check the helper itself without connecting anything, run
`SecretaryAIConnector.exe --selfcheck`. It should end with `selfcheck: PASS`.

## For engineers: build

```bash
pip install pyinstaller -r connector/requirements.txt
python scripts/build_qb_connector.py      # build, --selfcheck, stage
```

The script copies the executable to `desktop/src-tauri/resources/` (git-ignored).
`desktop/src-tauri/tauri.windows.conf.json` bundles it into the Windows
installer, and `desktop/src-tauri/src/connector.rs` can launch it
(`start_connector`). The dashboard's "Connect QuickBooks Desktop" button uses the
narrower `launch_qb_helper` command instead: it accepts only a UUID company id and
the Conductor end-user id from `/api/setup/qb-desktop/start`, and takes the server
address from the build, never from the webview. `start_connector` now also takes
the server address from the build. On a computer where the helper has never
registered, `launch_qb_helper` first calls `POST /api/connectors/registration-code`
from Rust with the signed-in session and passes the one-time code to the helper as
`SECRETARY_REGISTRATION_CODE`; the helper redeems it at
`POST /api/connectors/register-with-code` (see
`backend/app/services/connector_registration_codes.py` and migration
`backend/supabase/migrations/20261222190000_connector_registration_codes.sql`,
which must be applied before this ships). A Windows installer build fails if the file was not staged,
so the release workflow (`release-desktop.yml`) builds it first. macOS and Linux
installers do not include it.

Tests: `python -m pytest connector/tests -q` (offline; includes packaging
consistency checks in `connector/tests/test_packaging.py`).
