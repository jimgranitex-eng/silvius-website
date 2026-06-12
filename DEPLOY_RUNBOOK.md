# Silvius Empire Deployment Runbook (A++)

## 1. Render Environment Configuration
| Key | Value | Purpose |
|---|---|---|
| `SILVIUS_DB_PATH` | `/var/data/silvius_data.db` | Routes data to Persistent Disk. |
| `RESEND_API_KEY` | `re_...` | Enables live email dispatch. |
| `ADMIN_API_KEY` | `your_secret` | Authorizes Studio and Dashboard. |
| `CAVEMAN_ENABLED` | `1` | Activates token-saving brevity skills. |
| `AI_PROXY_URL` | `http://127.0.0.1:8082` | Routes synthesis via local proxy. |

## 2. Persistent Storage (Mandatory)
1. Go to **Render Dashboard** -> **Disks**.
2. Add a Disk named `silvius-storage` with Mount Path `/var/data`.
3. Size: `1 GB`.

## 3. Data Migration
If moving from a local dev environment to Render for the first time:
```bash
python migrate_datastore.py
```

## 4. Pre-Flight Check
```bash
python -m py_compile app.py
```