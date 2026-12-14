OPTIFLOW 3.0 - WINDOWS 64-BIT

Run Optiflow-3.0-Setup.exe and follow the prompts. The installer is per-user
and does not require administrator access. It includes Python, CPU inference
dependencies, and required detection and traffic-model files. No Python
installation or NVIDIA graphics card is required.

DATABASE AND ACCOUNTS
The installer configures the shared Supabase project with its public anon key,
so users can access the same database. The key is client-side configuration;
the installer does not contain a service_role key. Existing account approval
and database migrations remain controlled by the administrator.

EMAIL
For email verification and password resets, configure SMTP_SERVER, SMTP_PORT,
SENDER_EMAIL, and SENDER_PASSWORD in .env beside the installed EXE. Never
share the sender password or post the .env file online.
Existing account approval and database migrations are still required.

To explore the dashboard without an account or database, double-click
Preview.cmd in the installed application folder. This starts simulation mode
and does not save real incidents.

LOCAL DATA
Logs, screenshots, and local records are stored in:
  %LOCALAPPDATA%\SystemOptiflow
Your per-user local records remain in this folder when the application is
updated or uninstalled. Back them up or remove them separately if desired.

TROUBLESHOOTING
If Windows blocks an unsigned download, verify its source and SHA256 checksum
with your administrator. This installer has no code-signing certificate.
For startup problems, check dashboard.log and console.log in the data folder.
Detection performance depends on your CPU, footage, and camera settings.

SOURCE
https://github.com/dager33x/SystemOptiflow/tree/new-update
