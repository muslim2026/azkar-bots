# azkar-bots

Telegram azkar bot scripts, one commit per version, oldest to newest:

1. azkar_bot.py (first version)
2. azkar_bot1.py
3. azkar_bot2.py (the live one)
4. update package: azkar_daily_content.json, azkar_bot3.py
5. azkar_bot4.py (Previous/Next buttons on morning and evening adhkar, same message edited in place) and the updated azkar_daily_content.json (21 morning, 19 evening; Ikhlas, Falaq and Nas are separate title items with "3 times")

6. azkar_bot5.py (/sabah and /masaa show the activation menu when not activated and the adhkar directly when activated; evening adhkar are sent one hour after Asr in the capital of the user's country, from the AlAdhan API; Previous/Next flow unchanged)

7. azkar_bot6.py (fasting reminders for Monday/Thursday and the White Days, optional images and a per-user Hijri-day adjustment; owner broadcast with media; users reach the owner only through the "✉️ راسل المالك" button; group admins can open settings to all members). Requires hijri-converter.

The token is read from the BOT_TOKEN environment variable. No secrets in the repo.
The daily content stays inactive until "approved" in azkar_daily_content.json is set to true by the owner.

## Render deployment files (added for a single web-service worker)

The Render container runs `azkar_bot4.py` using the `BOT_TOKEN` secret and exposes `GET /healthz` on `PORT`. Chat configuration and owner settings live in `AZKAR_DATA_DIR` (default `/data`). The JSON source file `azkar_daily_content.json` is copied read-only with the app; its owner approval flag is kept as committed and is not changed by deployment. Render's free filesystem is ephemeral, so chat configuration will reset on container replacement unless an approved encrypted backup is available. The local hourly snapshots are not durable external backups.

An optional daily export creates an in-memory tar stream of the JSON state, pipes it to `age` encryption, sends only the encrypted archive to the owner via Telegram, and removes the encrypted temporary file. It is disabled by default (`AZKAR_BACKUP_ENABLED=false`) and only activates when explicitly enabled with `BACKUP_AGE_RECIPIENT=age1...`; if the recipient or `age` is unavailable it fails closed, never sending plaintext. Test restoration/decryption before relying on it.
8. azkar_bot7.py (fasting reminders on by default for every chat at 20:00; morning 07:00 and evening 17:00 on by default for new chats only; Mecca time when no country is chosen; stop / change time / settings buttons on every reminder). azkar_bot6.py kept.
