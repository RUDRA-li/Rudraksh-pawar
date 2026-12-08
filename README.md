# Group Locker

A Flask dashboard that logs in with an Instagram `sessionid` using `instagrapi`,
then checks a configured Direct group thread title and attempts to restore it.

## Local run
Python 3.10+:
```bash
pip install -r requirements.txt
python app.py
```
Open http://127.0.0.1:10000

## Render
Push this folder to GitHub and create a Render Web Service from the repository.
Use the included `render.yaml`. The service uses one Gunicorn worker because the
Instagram client and monitor live in process memory.

## Important security and reliability notes
- Only enter a session ID for an account you own or are authorized to manage.
- The browser sends the session ID to your server. Use HTTPS, keep the Render service
  private, do not share its URL, and never paste the session ID into chat or logs.
- The app does not write the session ID to config files or log it. It exists in server
  memory while connected and is lost on restart/redeploy.
- This uses an unofficial third-party Instagram client/private endpoints, not Meta's
  official API. Instagram can change endpoints, reject sessions, require checkpoints,
  rate-limit requests, or restrict accounts. No guarantee of continuous operation.
- A 5-second poll may be too frequent and can trigger rate limits. Increase the interval
  if requests fail or Instagram challenges the account.
- `instagrapi` documents `login_by_sessionid`, `direct_thread`, and
  `direct_thread_update_title`; see its Direct usage guide.
